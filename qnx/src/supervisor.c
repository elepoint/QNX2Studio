#include <dirent.h>
#include <errno.h>
#include <limits.h>
#include <pthread.h>
#include <signal.h>
#include <spawn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/iofunc.h>
#include <sys/dispatch.h>
#include <sys/slog2.h>
#include <sys/stat.h>
#include <sys/syspage.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

#include "twin_ipc.h"

extern char **environ;

static void on_sigchld(int signo) {
    (void)signo;
}

static size_t count_leaves(const char *path, int remaining_depth) {
    DIR *dir = opendir(path);
    if (!dir) return 0;

    size_t leaves = 0;
    struct dirent *entry;
    while ((entry = readdir(dir)) != NULL) {
        if (entry->d_name[0] == '.') continue;

        char child[PATH_MAX];
        int length = snprintf(child, sizeof(child), "%s/%s", path, entry->d_name);
        if (length < 0 || (size_t)length >= sizeof(child)) continue;

        struct stat info;
        if (lstat(child, &info) == -1) continue;
        if (S_ISREG(info.st_mode)) {
            ++leaves;
        } else if (S_ISDIR(info.st_mode) && remaining_depth > 1) {
            leaves += count_leaves(child, remaining_depth - 1);
        }
    }
    closedir(dir);
    return leaves;
}

static void report_recovery(int coid, slog2_buffer_t log, double recovery_ms) {
    if (coid >= 0) {
        twin_req_t req = {
            .hdr.type = 0, .msg_type = MSG_NOTIFY_RECOVERY, .recovery_ms = recovery_ms
        };
        twin_reply_t reply;
        if (MsgSend(coid, &req, sizeof(req), &reply, sizeof(reply)) == -1)
            perror("MsgSend recovery");
        name_close(coid);
    }
    if (log && slog2f(log, 0, SLOG2_NOTICE, "qpp recovered: recovery_ms=%.3f", recovery_ms) == -1)
        perror("slog2f");
    printf("[supervisor] qpp recovered: recovery_ms=%.3f\n", recovery_ms);
}

static void terminate_child(pid_t child) {
    if (kill(child, SIGTERM) == -1 && errno == ESRCH) return;
    const struct timespec step = {.tv_nsec = 10000000L};
    for (int i = 0; i < 25; ++i) {
        pid_t ended = waitpid(child, NULL, WNOHANG);
        if (ended == child || (ended == -1 && errno == ECHILD)) return;
        nanosleep(&step, NULL);
    }
    /* Escalate to SIGKILL if qpp hung during startup before reaching sigwait(). */
    kill(child, SIGKILL);
    while (waitpid(child, NULL, 0) == -1 && errno == EINTR) {}
}

int main(int argc, char **argv) {
    setvbuf(stdout, NULL, _IOLBF, 0);
    char *catalog = argc > 1 ? argv[1] : "/tmp/robotic_workcell.json";
    char *mount = argc > 2 ? argv[2] : "/dev/twin";
    char *qpp = argc > 3 ? argv[3] : "/tmp/qpp";
    char *args[] = {qpp, "-s", "-c", catalog, "-m", mount, NULL};

    struct sigaction chld_sa = {.sa_handler = on_sigchld, .sa_flags = SA_NOCLDSTOP};
    sigemptyset(&chld_sa.sa_mask);
    if (sigaction(SIGCHLD, &chld_sa, NULL) == -1) {
        perror("sigaction SIGCHLD");
        return EXIT_FAILURE;
    }

    sigset_t wait_set, orig_mask;
    sigemptyset(&wait_set);
    sigaddset(&wait_set, SIGINT);
    sigaddset(&wait_set, SIGTERM);
    sigaddset(&wait_set, SIGCHLD);
    if (pthread_sigmask(SIG_BLOCK, &wait_set, &orig_mask) != 0) {
        perror("pthread_sigmask");
        return EXIT_FAILURE;
    }

    posix_spawnattr_t spawn_attr;
    if (posix_spawnattr_init(&spawn_attr) != 0) {
        perror("posix_spawnattr_init");
        return EXIT_FAILURE;
    }
    posix_spawnattr_setflags(&spawn_attr, POSIX_SPAWN_SETSIGMASK);
    posix_spawnattr_setsigmask(&spawn_attr, &orig_mask);

    slog2_buffer_set_config_t config = {
        .num_buffers = 1, .buffer_set_name = "supervisor", .verbosity_level = SLOG2_NOTICE,
        .buffer_config = {{.buffer_name = "watchdog", .num_pages = 1}}
    };
    slog2_buffer_t log;
    if (slog2_register(&config, &log, 0) == -1) {
        perror("slog2_register");
        log = NULL;
    }

    const uint64_t cps = SYSPAGE_ENTRY(qtime)->cycles_per_sec;
    const uint64_t min_settle_cycles = (cps + 199) / 200;
    const struct timespec poll_interval = {.tv_nsec = 5000000L};
    int stopping = 0;
    uint64_t t0 = 0;
    int coid = -1;
    pid_t child = -1;

    while (!stopping) {
        int error = posix_spawn(&child, qpp, NULL, &spawn_attr, args, environ);
        if (error != 0) {
            fprintf(stderr, "posix_spawn %s: %s\n", qpp, strerror(error));
            child = -1;
            break;
        }

        uint64_t deadline = ClockCycles() + 3 * cps;
        int ready = 0;
        size_t previous_leaves = 0;
        uint64_t stable_since = 0;
        while (!stopping) {
            pid_t ended = waitpid(child, NULL, WNOHANG);
            if (ended == -1 && errno == EINTR) continue;
            if (ended == -1) perror("waitpid");
            if (ended != 0) {
                child = -1;
                if (ended == -1) goto cleanup;
                break;
            }
            if (!ready) {
                size_t leaves = count_leaves(mount, 6);
                uint64_t now = ClockCycles();
                if (now >= deadline) {
                    fprintf(stderr, "qpp mount %s not ready after 3s\n", mount);
                    goto cleanup;
                }
                if (leaves > 0 && leaves == previous_leaves && stable_since != 0
                    && (now - stable_since) >= min_settle_cycles) {
                    ready = 1;
                    if (t0 != 0) {
                        report_recovery(coid, log, (double)(now - t0) * 1e3 / (double)cps);
                        coid = -1;
                        t0 = 0;
                    }
                    printf("[supervisor] qpp pid=%d ready at %s\n", (int)child, mount);
                    continue;
                }
                if (leaves != previous_leaves || stable_since == 0) {
                    previous_leaves = leaves;
                    stable_since = leaves > 0 ? now : 0;
                }
            }
            int sig = ready ? sigwaitinfo(&wait_set, NULL)
                            : sigtimedwait(&wait_set, NULL, &poll_interval);
            if (sig == SIGINT || sig == SIGTERM) {
                stopping = 1;
                break;
            }
        }
        if (stopping) break;
        if (t0 != 0) {
            fprintf(stderr, "replacement qpp exited before %s became ready\n", mount);
            break;
        }
        t0 = ClockCycles();
        coid = name_open(TWIN_SAFETY_NAME, 0);
        if (coid >= 0 && MsgSendPulse(coid, 50, PULSE_ESTOP_CODE, 0) == -1)
            perror("MsgSendPulse E-stop");
    }

cleanup:
    posix_spawnattr_destroy(&spawn_attr);
    if (coid >= 0) name_close(coid);
    if (child > 0) terminate_child(child);
    return stopping ? EXIT_SUCCESS : EXIT_FAILURE;
}
