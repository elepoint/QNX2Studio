#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <pthread.h>
#include <sched.h>
#include <signal.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/iofunc.h>
#include <sys/dispatch.h>
#include <sys/netmgr.h>
#include <sys/slog2.h>
#include <sys/syspage.h>
#include <time.h>
#include <unistd.h>

#include "twin_ipc.h"

#define TWIN_ROOT "/dev/twin"
#define PERIOD_NS 1000000L
#define MAIN_PRIORITY 50
#define WORKER_PRIORITY 10
#define JITTER_SAMPLES 1000
#define QUEUE_CAPACITY 64

enum work_kind {
    WORK_NONE,
    WORK_SYNC_ALL_RUN,
    WORK_SYNC_ALL_TRIP,
    WORK_RESCAN_AND_TRIP,
    WORK_ACTUATE_ONE,
    WORK_RECORD_BLOCKED
};

struct work_item {
    enum work_kind kind;
    unsigned generation;
    char path[sizeof(((twin_req_t *)0)->path)];
    char value[sizeof(((twin_req_t *)0)->value)];
};

static struct {
    pthread_mutex_t mutex;
    pthread_cond_t ready;
    enum twin_safety_state state;
    bool recovering;
    bool stopping;
    unsigned generation;
    size_t head;
    size_t count;
    struct work_item items[QUEUE_CAPACITY];
} work = {
    .mutex = PTHREAD_MUTEX_INITIALIZER,
    .ready = PTHREAD_COND_INITIALIZER,
    .state = SAFETY_RUN
};

static volatile sig_atomic_t stopping;
static slog2_buffer_t log_buffer;

static void stop(int signo) {
    (void)signo;
    stopping = 1;
}

static void enqueue(enum work_kind kind, const char *path, const char *value) {
    struct work_item *item = &work.items[(work.head + work.count) % QUEUE_CAPACITY];
    item->kind = kind;
    item->generation = work.generation;
    if (path) strcpy(item->path, path);
    if (value) strcpy(item->value, value);
    work.count++;
    pthread_cond_signal(&work.ready);
}

static void transition(enum work_kind kind) {
    pthread_mutex_lock(&work.mutex);
    work.state = kind == WORK_SYNC_ALL_RUN ? SAFETY_RUN : SAFETY_TRIP;
    work.recovering = (kind == WORK_NONE);
    /* A global state change supersedes queued requests from the old state. */
    work.generation++;
    work.count = 0;
    if (kind != WORK_NONE) enqueue(kind, NULL, NULL);
    pthread_mutex_unlock(&work.mutex);
}

static bool current_work(const struct work_item *item) {
    pthread_mutex_lock(&work.mutex);
    bool current = !work.stopping && !work.recovering && item->generation == work.generation
        && (item->kind != WORK_ACTUATE_ONE || work.state == SAFETY_RUN)
        && (item->kind != WORK_RECORD_BLOCKED || work.state == SAFETY_TRIP);
    pthread_mutex_unlock(&work.mutex);
    return current;
}

static void write_signal(const struct work_item *item, const char *path,
                         const char *signal_name, const char *text) {
    char file[PATH_MAX];
    if (snprintf(file, sizeof(file), "%s/%s?text", path, signal_name) >= (int)sizeof(file)) return;

    int fd = open(file, O_WRONLY);
    if (fd == -1) {
        if (current_work(item))
            slog2f(log_buffer, 0, SLOG2_WARNING, "open %s failed for %s", signal_name, path);
        return;
    }
    /* The single writer completes each authorized write before applying a queued TRIP.
       Keep QPP IPC outside the mutex so it cannot stall the real-time receiver. */
    if (current_work(item)) {
        size_t length = strlen(text);
        if (write(fd, text, length) != (ssize_t)length && current_work(item))
            slog2f(log_buffer, 0, SLOG2_WARNING, "write %s failed for %s", signal_name, path);
    }
    close(fd);
}

static void actuate_one(const struct work_item *item) {
    char file[PATH_MAX], value[32];
    snprintf(file, sizeof(file), "%s/.State.control?text", item->path);
    int fd = open(file, O_RDONLY);
    if (fd == -1) {
        if (current_work(item))
            slog2f(log_buffer, 0, SLOG2_WARNING, "open .State.control failed for %s", item->path);
        return;
    }
    ssize_t length = read(fd, value, sizeof(value));
    close(fd);
    /* QPP text reads include a terminating NUL. */
    if (length > 0 && value[length - 1] == '\0') length--;
    while (length > 0 && (value[length - 1] == '\r' || value[length - 1] == '\n')) length--;
    if (!current_work(item)) return;
    if (length == 3 && memcmp(value, "RUN", 3) == 0)
        write_signal(item, item->path, "State", "RUN\n");
    else if (length == 4 && memcmp(value, "STOP", 4) == 0)
        write_signal(item, item->path, "State", "STOP\n");
    else
        slog2f(log_buffer, 0, SLOG2_WARNING, "invalid .State.control value for %s", item->path);
}

/* Walk the current QPP tree on each sync, including after a remount. */
static void sync_tree(const struct work_item *item, const char *path, unsigned depth) {
    if (!current_work(item)) return;
    DIR *dir = opendir(path);
    if (!dir) return;

    struct dirent *entry;
    while (current_work(item) && (entry = readdir(dir)) != NULL) {
        if (entry->d_name[0] == '.') continue;
        char child[PATH_MAX];
        if (snprintf(child, sizeof(child), "%s/%s", path, entry->d_name) >= (int)sizeof(child))
            continue;
        struct stat info;
        if (!current_work(item) || lstat(child, &info) == -1) continue;
        if (S_ISDIR(info.st_mode) && depth < 5) {
            sync_tree(item, child, depth + 1);
        } else if (S_ISREG(info.st_mode) && strcmp(entry->d_name, "State") == 0
                   && current_work(item)) {
            char ctrl[PATH_MAX];
            if (snprintf(ctrl, sizeof(ctrl), "%s/.State.control", path) < (int)sizeof(ctrl)
                && access(ctrl, F_OK) == 0) {
                if (item->kind == WORK_SYNC_ALL_RUN)
                    write_signal(item, path, ".State.control", "RUN\n");
                write_signal(item, path, "State", item->kind == WORK_SYNC_ALL_RUN ? "RUN\n" : "TRIP\n");
            }
        }
    }
    closedir(dir);
}

static void *qpp_worker(void *unused) {
    (void)unused;
    pthread_mutex_lock(&work.mutex);
    while (!work.stopping) {
        if (work.recovering || work.count == 0) {
            pthread_cond_wait(&work.ready, &work.mutex);
            continue;
        }
        struct work_item item = work.items[work.head];
        work.head = (work.head + 1) % QUEUE_CAPACITY;
        work.count--;
        pthread_mutex_unlock(&work.mutex);

        if (item.kind == WORK_ACTUATE_ONE) {
            if (current_work(&item)) actuate_one(&item);
        } else if (item.kind == WORK_RECORD_BLOCKED) {
            if (current_work(&item)) {
                char line[sizeof(item.value) + 1];
                snprintf(line, sizeof(line), "%s\n", item.value);
                write_signal(&item, item.path, ".State.control", line);
            }
        } else {
            sync_tree(&item, TWIN_ROOT, 0);
        }
        pthread_mutex_lock(&work.mutex);
    }
    pthread_mutex_unlock(&work.mutex);
    return NULL;
}

static int start_worker(pthread_t *worker) {
    pthread_attr_t attr;
    int error = pthread_attr_init(&attr);
    if (error != 0) return error;

    struct sched_param priority = {.sched_priority = WORKER_PRIORITY};
    error = pthread_attr_setinheritsched(&attr, PTHREAD_EXPLICIT_SCHED);
    if (error == 0) error = pthread_attr_setschedpolicy(&attr, SCHED_RR);
    if (error == 0) error = pthread_attr_setschedparam(&attr, &priority);
    if (error == 0) error = pthread_create(worker, &attr, qpp_worker, NULL);
    pthread_attr_destroy(&attr);
    return error;
}

struct jitter_window {
    uint64_t previous;
    size_t next;
    size_t count;
    double samples[JITTER_SAMPLES];
};

static void record_tick(struct jitter_window *jitter, double us_per_cycle) {
    uint64_t now = ClockCycles();
    if (jitter->previous != 0) {
        double error = (double)(now - jitter->previous) * us_per_cycle - 1000.0;
        jitter->samples[jitter->next] = error < 0.0 ? -error : error;
        jitter->next = (jitter->next + 1) % JITTER_SAMPLES;
        if (jitter->count < JITTER_SAMPLES) jitter->count++;
    }
    jitter->previous = now;
}

static int compare_jitter(const void *left, const void *right) {
    double a = *(const double *)left, b = *(const double *)right;
    return (a > b) - (a < b);
}

static void get_stats(twin_reply_t *reply, const struct jitter_window *jitter) {
    size_t count = jitter->count;
    if (count == 0) return;

    double sorted[JITTER_SAMPLES], sum = 0.0;
    memcpy(sorted, jitter->samples, count * sizeof(sorted[0]));
    for (size_t i = 0; i < count; i++) sum += sorted[i];
    qsort(sorted, count, sizeof(sorted[0]), compare_jitter);
    reply->min_us = sorted[0];
    reply->avg_us = sum / (double)count;
    reply->p99_us = sorted[(99 * count + 99) / 100 - 1];
    reply->max_us = sorted[count - 1];
}

static bool valid_device_path(const char *path) {
    if (strncmp(path, TWIN_ROOT "/", sizeof(TWIN_ROOT)) != 0 || strchr(path, '?')) return false;
    const char *component = path + sizeof(TWIN_ROOT);
    unsigned depth = 1;
    while (*component && *component != '.' && *component != '/' && depth <= 5) {
        component = strchr(component, '/');
        if (!component) return true;
        component++;
        depth++;
    }
    return false;
}

static int receive_loop(int chid) {
    struct jitter_window jitter = {0};
    double us_per_cycle = 1e6 / (double)SYSPAGE_ENTRY(qtime)->cycles_per_sec;
    uint32_t recovery_count = 0;
    double last_recovery_ms = 0.0;

    while (!stopping) {
        twin_req_t req = {0};
        struct _msg_info info;
        int rcvid = MsgReceive(chid, &req, sizeof(req), &info);
        if (rcvid == -1) {
            if (errno == EINTR) continue;
            return errno;
        }
        if (rcvid == 0 && req.hdr.code == PULSE_TICK_CODE) {
            record_tick(&jitter, us_per_cycle);
            continue;
        }
        if (rcvid == 0) {
            if (req.hdr.code == _PULSE_CODE_DISCONNECT) ConnectDetach(req.hdr.scoid);
            if (req.hdr.code == _PULSE_CODE_UNBLOCK) MsgError(req.hdr.value.sival_int, EINTR);
            if (req.hdr.code == PULSE_ESTOP_CODE) {
                transition(WORK_NONE);
                slog2f(log_buffer, 0, SLOG2_NOTICE, "E-STOP pulse: TRIP latched, awaiting QPP recovery");
            }
            continue;
        }
        if (req.hdr.type == _IO_CONNECT) {
            MsgReply(rcvid, EOK, NULL, 0);
            continue;
        }
        if (req.hdr.type != 0) {
            MsgError(rcvid, ENOSYS);
            continue;
        }
        if (info.msglen != sizeof(req) || info.srcmsglen != sizeof(req)) {
            MsgError(rcvid, EINVAL);
            continue;
        }

        twin_reply_t reply = {.ok = 1, .reason = "OK"};
        switch (req.msg_type) {
        case MSG_GET_STATS:
            get_stats(&reply, &jitter);
            break;
        case MSG_BREACH:
            transition(WORK_SYNC_ALL_TRIP);
            slog2f(log_buffer, 0, SLOG2_NOTICE, "BREACH: TRIP latched");
            break;
        case MSG_RESET:
            transition(WORK_SYNC_ALL_RUN);
            slog2f(log_buffer, 0, SLOG2_NOTICE, "RESET: RUN");
            break;
        case MSG_NOTIFY_RECOVERY:
            transition(WORK_RESCAN_AND_TRIP);
            recovery_count++;
            last_recovery_ms = req.recovery_ms;
            slog2f(log_buffer, 0, SLOG2_NOTICE, "QPP recovered: TRIP queued, recovery_ms=%.3f",
                   last_recovery_ms);
            break;
        case MSG_ACTUATE:
            if (work.state == SAFETY_TRIP) {
                reply.ok = 0;
                strcpy(reply.reason, "TRIP_LATCHED");
                slog2f(log_buffer, 0, SLOG2_NOTICE, "ACTUATE rejected: TRIP_LATCHED");
                break;
            }
            if (!memchr(req.path, '\0', sizeof(req.path)) || !valid_device_path(req.path)
                || !memchr(req.value, '\0', sizeof(req.value))
                || (strcmp(req.value, "RUN") != 0 && strcmp(req.value, "STOP") != 0)) {
                reply.ok = 0;
                strcpy(reply.reason, "INVALID_ARG");
                break;
            }
            pthread_mutex_lock(&work.mutex);
            bool full = work.count == QUEUE_CAPACITY;
            if (!full) enqueue(WORK_ACTUATE_ONE, req.path, NULL);
            pthread_mutex_unlock(&work.mutex);
            if (full) {
                MsgError(rcvid, EAGAIN);
                continue;
            }
            break;
        case MSG_TEST_BLOCKED:
            if (!memchr(req.path, '\0', sizeof(req.path)) || !valid_device_path(req.path)
                || !memchr(req.value, '\0', sizeof(req.value))
                || (strcmp(req.value, "RUN") != 0 && strcmp(req.value, "STOP") != 0)) {
                reply.ok = 0;
                strcpy(reply.reason, "INVALID_ARG");
                break;
            }
            reply.ok = 0;
            if (work.state == SAFETY_TRIP) {
                pthread_mutex_lock(&work.mutex);
                bool full = work.count == QUEUE_CAPACITY;
                if (!full) enqueue(WORK_RECORD_BLOCKED, req.path, req.value);
                pthread_mutex_unlock(&work.mutex);
                if (full) {
                    MsgError(rcvid, EAGAIN);
                    continue;
                }
                strcpy(reply.reason, "TRIP_LATCHED");
                slog2f(log_buffer, 0, SLOG2_NOTICE, "TEST_BLOCKED rejected: TRIP_LATCHED");
            } else {
                strcpy(reply.reason, "LATCH_CLEARED");
                slog2f(log_buffer, 0, SLOG2_NOTICE, "TEST_BLOCKED rejected: LATCH_CLEARED");
            }
            break;
        default:
            reply.ok = 0;
            strcpy(reply.reason, "INVALID_ARG");
            break;
        }
        reply.safety_state = work.state;
        reply.recovery_count = recovery_count;
        reply.last_recovery_ms = last_recovery_ms;
        MsgReply(rcvid, EOK, &reply, sizeof(reply));
    }
    return 0;
}

int main(void) {
    setvbuf(stdout, NULL, _IOLBF, 0);
    slog2_buffer_set_config_t config = {
        .num_buffers = 1, .buffer_set_name = "safety_ctrl", .verbosity_level = SLOG2_NOTICE,
        .buffer_config = {{.buffer_name = "interlock", .num_pages = 1}}
    };
    if (slog2_register(&config, &log_buffer, 0) == -1) {
        perror("slog2_register");
        return EXIT_FAILURE;
    }
    struct sigaction action = {.sa_handler = stop};
    sigemptyset(&action.sa_mask);
    if (sigaction(SIGINT, &action, NULL) == -1 || sigaction(SIGTERM, &action, NULL) == -1) {
        perror("sigaction");
        return EXIT_FAILURE;
    }

    /* Pin channel priority (_NTO_CHF_FIXED_PRIORITY) so prio-10 IPC senders never demote prio-50 RT thread. */
    int chid = ChannelCreate(_NTO_CHF_FIXED_PRIORITY | _NTO_CHF_UNBLOCK
                             | _NTO_CHF_DISCONNECT | _NTO_CHF_SENDER_LEN);
    if (chid == -1) {
        perror("ChannelCreate");
        return EXIT_FAILURE;
    }
    dispatch_t *dpp = dispatch_create_channel(chid, 0);
    if (!dpp) {
        perror("dispatch_create_channel");
        ChannelDestroy(chid);
        return EXIT_FAILURE;
    }
    name_attach_t *attach = name_attach(dpp, TWIN_SAFETY_NAME, 0);
    if (!attach) {
        perror("name_attach");
        dispatch_destroy(dpp);
        ChannelDestroy(chid);
        return EXIT_FAILURE;
    }
    int result = EXIT_FAILURE;
    int coid = ConnectAttach(ND_LOCAL_NODE, 0, attach->chid, _NTO_SIDE_CHANNEL, 0);
    if (coid == -1) {
        perror("ConnectAttach");
        goto detach_name;
    }
    struct sigevent event;
    SIGEV_PULSE_INIT(&event, coid, MAIN_PRIORITY, PULSE_TICK_CODE, 0);
    timer_t timer;
    if (timer_create(CLOCK_MONOTONIC, &event, &timer) == -1) {
        perror("timer_create");
        goto detach_connection;
    }

    sigset_t signals;
    sigemptyset(&signals);
    sigaddset(&signals, SIGINT);
    sigaddset(&signals, SIGTERM);
    pthread_sigmask(SIG_BLOCK, &signals, NULL);
    pthread_t worker;
    int error = start_worker(&worker);
    pthread_sigmask(SIG_UNBLOCK, &signals, NULL);
    if (error != 0) {
        fprintf(stderr, "start QPP worker: %s\n", strerror(error));
        goto delete_timer;
    }

    struct sched_param priority = {.sched_priority = MAIN_PRIORITY};
    struct itimerspec interval = {
        .it_value.tv_nsec = PERIOD_NS, .it_interval.tv_nsec = PERIOD_NS
    };
    if (timer_settime(timer, 0, &interval, NULL) == -1) {
        perror("timer_settime");
    } else if ((error = pthread_setschedparam(pthread_self(), SCHED_FIFO, &priority)) != 0) {
        fprintf(stderr, "set SCHED_FIFO: %s\n", strerror(error));
    } else {
        error = receive_loop(attach->chid);
        if (error != 0)
            slog2f(log_buffer, 0, SLOG2_ERROR, "IPC receive loop failed: %s", strerror(error));
        result = error == 0 ? EXIT_SUCCESS : EXIT_FAILURE;
    }

    pthread_mutex_lock(&work.mutex);
    work.stopping = true;
    pthread_cond_signal(&work.ready);
    pthread_mutex_unlock(&work.mutex);
    pthread_join(worker, NULL);
delete_timer:
    timer_delete(timer);
detach_connection:
    ConnectDetach(coid);
detach_name:
    name_detach(attach, NAME_FLAG_DETACH_SAVEDPP);
    dispatch_destroy(dpp);
    ChannelDestroy(chid);
    return result;
}
