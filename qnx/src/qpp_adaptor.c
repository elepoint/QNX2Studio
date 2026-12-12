#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <netinet/in.h>
#include <poll.h>
#include <signal.h>
#include <spawn.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <sys/iofunc.h>
#include <sys/dispatch.h>
#include <sys/json.h>
#include <sys/slog2.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/time.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

#include "twin_ipc.h"

#define TWIN_ROOT "/dev/twin"
#define LOAD_GEN "/tmp/load_gen"
#define HTTP_PORT 1502
#define MAX_HEADERS 8192
#define MAX_BODY 8192
#define JSON_CAPACITY (64 * 1024)

struct signal_entry {
    char *name;
    json_decoder_t *metadata;
    bool has_control;
    struct signal_entry *next;
};

struct device {
    char *path;
    struct signal_entry *signals;
    struct device *next;
};

extern char **environ;
static struct device *devices;
static dev_t cache_dev;
static uint32_t cache_recovery_count;
static int safety_coid = -1;
static pid_t load_pid;
static volatile sig_atomic_t stopping;
static slog2_buffer_t log_buffer;
/* OBSERVE (default): only GET is served; every other method is rejected before any handler runs. */
static bool observe_mode = true;

static const char *access_mode_name(void) {
    return observe_mode ? "OBSERVE" : "CONTROL";
}

static void stop(int signo) {
    (void)signo;
    stopping = 1;
}

static const char *basename_of(const char *path) {
    return strrchr(path, '/') + 1;
}

static const char *json_string(json_decoder_t *json, const char *name) {
    const char *value = NULL;
    if (json_decoder_push_object(json, NULL, false) == JSON_DECODER_OK)
        json_decoder_get_string(json, name, &value, true);
    json_decoder_reset(json);
    json_decoder_get_status(json, true);
    return value ? value : "";
}

static char *read_text(const char *path, bool metadata) {
    int fd = open(path, O_RDONLY | O_NONBLOCK);
    if (fd == -1) return NULL;

    size_t capacity = 256;
    if (metadata) {
        struct stat info;
        if (fstat(fd, &info) == -1 || info.st_size <= 0 || info.st_size > INT_MAX) {
            close(fd);
            return NULL;
        }
        capacity = (size_t)info.st_size;
    }

    char *text = NULL;
    while (capacity <= INT_MAX) {
        text = malloc(capacity + 1);
        if (!text) break;
        ssize_t n = read(fd, text, capacity);
        if (n >= 0) {
            text[n] = '\0';
            size_t end = strlen(text);
            while (end && (text[end - 1] == '\n' || text[end - 1] == '\r')) --end;
            text[end] = '\0';
            break;
        }
        int error = errno;
        free(text);
        text = NULL;
        // QPP requires each text-mode value to be read in one call.
        if (error != ENOBUFS) break;
        capacity *= 2;
    }
    close(fd);
    return text;
}

static json_decoder_t *read_metadata(const char *path) {
    char *text = read_text(path, true);
    if (!text) return NULL;
    json_decoder_t *meta = json_decoder_create();
    if (meta && (json_decoder_parse_json_str(meta, text) != JSON_DECODER_OK
                 || json_decoder_type(meta, NULL) != JSON_TYPE_OBJECT)) {
        json_decoder_destroy(meta);
        meta = NULL;
    }
    free(text);
    return meta;
}

static void clear_devices(void) {
    while (devices) {
        struct device *device = devices;
        devices = device->next;
        while (device->signals) {
            struct signal_entry *signal = device->signals;
            device->signals = signal->next;
            json_decoder_destroy(signal->metadata);
            free(signal->name);
            free(signal);
        }
        free(device->path);
        free(device);
    }
}

static bool scan(const char *branch, unsigned depth) {
    DIR *dir = opendir(branch);
    if (!dir) return false;

    bool complete = true;
    struct device *device = NULL;
    struct dirent *entry;
    while (complete && (entry = readdir(dir)) != NULL) {
        const char *name = entry->d_name;
        if (name[0] == '.') continue;

        char path[PATH_MAX];
        int length = snprintf(path, sizeof(path), "%s/%s", branch, name);
        if (length >= (int)sizeof(path)) continue;
        struct stat info;
        if (lstat(path, &info) == -1) continue;
        if (S_ISDIR(info.st_mode)) {
            if (depth < 5) complete = scan(path, depth + 1);
            continue;
        }
        if (!S_ISREG(info.st_mode)) continue;

        length = snprintf(path, sizeof(path), "%s/.%s.metadata", branch, name);
        if (length >= (int)sizeof(path)) continue;
        json_decoder_t *meta = read_metadata(path);
        if (!meta) continue;
        if (!device) {
            device = calloc(1, sizeof(*device));
            if (device) device->path = strdup(branch);
            if (!device || !device->path) {
                free(device);
                json_decoder_destroy(meta);
                complete = false;
                break;
            }
            device->next = devices;
            devices = device;
        }

        struct signal_entry *signal = calloc(1, sizeof(*signal));
        if (signal) signal->name = strdup(name);
        if (!signal || !signal->name) {
            free(signal);
            json_decoder_destroy(meta);
            complete = false;
            break;
        }
        if (strcmp(json_string(meta, "type"), "actuator") == 0) {
            length = snprintf(path, sizeof(path), "%s/.%s.control", branch, name);
            signal->has_control = length < (int)sizeof(path) && access(path, F_OK) == 0;
        }
        signal->metadata = meta;
        signal->next = device->signals;
        device->signals = signal;
    }
    closedir(dir);
    return complete;
}

static bool talk_to_safety(const twin_req_t *req, twin_reply_t *reply) {
    for (int attempt = 0; attempt < 2; ++attempt) {
        if (safety_coid == -1) {
            safety_coid = name_open(TWIN_SAFETY_NAME, _NAME_FLAG_COF_CLOEXEC);
            if (safety_coid == -1) return false;
        }
        if (MsgSend(safety_coid, req, sizeof(*req), reply, sizeof(*reply)) != -1) return true;
        name_close(safety_coid);
        safety_coid = -1;
    }
    return false;
}

static char *signal_text(const char *branch, const char *name) {
    char path[PATH_MAX];
    int length = snprintf(path, sizeof(path), "%s/%s?text", branch, name);
    return length < (int)sizeof(path) ? read_text(path, false) : NULL;
}

static bool has_state_signal(const struct device *device) {
    for (const struct signal_entry *s = device->signals; s; s = s->next) {
        if (strcmp(s->name, "State") == 0 && s->has_control
            && strcmp(json_string(s->metadata, "datatype"), "string") == 0)
            return true;
    }
    return false;
}

static void await_state_sync(const struct device *target, const char *expected) {
    const struct timespec step = {.tv_nsec = 1000000L};
    for (int attempt = 0; attempt < 100 && !stopping; ++attempt) {
        bool synced = true;
        for (const struct device *d = target ? target : devices; d; d = target ? NULL : d->next) {
            if (!has_state_signal(d)) continue;
            char *cur = signal_text(d->path, "State");
            if (cur && strcmp(cur, "TRIP") == 0 && strcmp(expected, "TRIP") != 0 && target) {
                free(cur);
                return;
            }
            bool match = cur && strcmp(cur, expected) == 0;
            free(cur);
            if (!match) {
                synced = false;
                break;
            }
        }
        if (synced) return;
        nanosleep(&step, NULL);
    }
}

static void await_control_sync(const struct device *target, const char *expected) {
    const struct timespec step = {.tv_nsec = 1000000L};
    for (int attempt = 0; attempt < 100 && !stopping; ++attempt) {
        char *state = signal_text(target->path, "State");
        bool still_trip = state && strcmp(state, "TRIP") == 0;
        free(state);
        if (!still_trip) return;
        char *cur = signal_text(target->path, ".State.control");
        bool match = cur && strcmp(cur, expected) == 0;
        free(cur);
        if (match) return;
        nanosleep(&step, NULL);
    }
}

static bool refresh_devices(twin_reply_t *stats) {
    const twin_req_t req = {.msg_type = MSG_GET_STATS};
    bool available = talk_to_safety(&req, stats) && stats->ok;
    struct stat root;
    if (stat(TWIN_ROOT, &root) == -1) {
        clear_devices();
        return available;
    }
    bool recovered = available && cache_recovery_count != stats->recovery_count;
    if (!devices || root.st_dev != cache_dev || access(devices->path, F_OK) == -1 || recovered) {
        clear_devices();
        if (scan(TWIN_ROOT, 0)) {
            cache_dev = root.st_dev;
            if (available) cache_recovery_count = stats->recovery_count;
            if (recovered && stats->safety_state == SAFETY_TRIP) await_state_sync(NULL, "TRIP");
            if (log_buffer) slog2f(log_buffer, 0, SLOG2_NOTICE, "Scanned %s signal tree", TWIN_ROOT);
        } else {
            clear_devices();
        }
    }
    return available;
}

static void add_signal(json_encoder_t *json, const struct device *device,
                       const struct signal_entry *signal) {
    char path[PATH_MAX];
    snprintf(path, sizeof(path), "%s/%s", device->path, signal->name);
    char *value = signal_text(device->path, signal->name);
    json_encoder_start_object(json, NULL);
    json_encoder_add_string(json, "path", path);
    json_encoder_add_string(json, "device_path", device->path);
    json_encoder_add_string(json, "device_id", basename_of(device->path));
    json_encoder_add_string(json, "signal", signal->name);
    json_encoder_add_string(json, "type", json_string(signal->metadata, "type"));
    json_encoder_add_string(json, "datatype", json_string(signal->metadata, "datatype"));
    json_encoder_add_bool(json, "has_control", signal->has_control);
    json_encoder_add_string(json, "description", json_string(signal->metadata, "description"));
    json_encoder_add_string(json, "value", value ? value : "");
    json_encoder_add_from_decoder(json, "metadata", signal->metadata, NULL);
    json_encoder_end_object(json);
    free(value);
}

static void add_reading(json_encoder_t *json, const struct device *device,
                        const struct signal_entry *sensor) {
    char *value = sensor ? signal_text(device->path, sensor->name) : NULL;
    const char *unit = value ? json_string(sensor->metadata, "unit") : "";
    const char *datatype = value ? json_string(sensor->metadata, "datatype") : "";
    const char *shown = value ? value : "";
    if (value && !*value) {
        if (!strcmp(datatype, "float") || !strcmp(datatype, "double")) shown = "0.0";
        else if (!strcmp(datatype, "boolean")) shown = "false";
        else if (!strncmp(datatype, "int", 3) || !strncmp(datatype, "uint", 4)) shown = "0";
    } else if (value && (!strcmp(datatype, "float") || !strcmp(datatype, "double"))) {
        char *dot = strchr(value, '.');
        if (dot) {
            char *end = value + strlen(value);
            while (end > dot + 2 && end[-1] == '0') --end;
            *end = '\0';
        }
    }
    char *reading = NULL;
    if (*shown && *unit && asprintf(&reading, "%s %s", shown, unit) == -1) {
        reading = NULL;
        json_encoder_set_status(json, JSON_ENCODER_NO_MEMORY);
    }
    json_encoder_add_string(json, "reading", reading ? reading : shown);
    free(reading);
    free(value);
}

static void add_device(json_encoder_t *json, const struct device *device) {
    const struct signal_entry *sensor = NULL;
    json_encoder_start_object(json, NULL);
    json_encoder_add_string(json, "device_path", device->path);
    json_encoder_add_string(json, "device_id", basename_of(device->path));
    const char *fields[] = {"device_type", "interlock_group", "state", "control_req"};
    const char *names[] = {"DeviceType", "InterlockGroup", "State", "State"};
    for (size_t i = 0; i < sizeof(fields) / sizeof(fields[0]); ++i) {
        const struct signal_entry *signal = device->signals;
        while (signal && strcmp(signal->name, names[i])) signal = signal->next;
        bool control = i == 3;
        char *value = signal && (!control || signal->has_control)
            ? signal_text(device->path, control ? ".State.control" : signal->name) : NULL;
        json_encoder_add_string(json, fields[i], value ? value : "");
        free(value);
    }
    for (const struct signal_entry *signal = device->signals; signal; signal = signal->next) {
        if (strcmp(json_string(signal->metadata, "type"), "sensor") == 0
            && (!sensor || strcmp(signal->name, sensor->name) < 0)) sensor = signal;
    }
    add_reading(json, device, sensor);
    json_encoder_end_object(json);
}

static bool append_row(json_encoder_t *json, json_encoder_t *row, int *capacity) {
    const char *encoded = json_encoder_buffer(row);
    if (!encoded) return false;
    int used = json_encoder_length(json);
    // Reserve room for the row, comma, and the closing array and object.
    size_t needed = (size_t)used + json_encoder_length(row) + 4;
    if (needed > INT_MAX) return false;
    if (needed > (size_t)*capacity) {
        while (needed > (size_t)*capacity)
            *capacity = *capacity <= INT_MAX / 2 ? *capacity * 2 : INT_MAX;
        if (json_encoder_reserve_space(json, *capacity - used) != JSON_ENCODER_OK) return false;
    }
    return json_encoder_add_json(json, NULL, encoded) == JSON_ENCODER_OK;
}

static bool add_tree(json_encoder_t *json, bool signals) {
    json_encoder_t *row = json_encoder_create();
    if (!row) return false;
    bool ok = true;
    int capacity = JSON_CAPACITY;

    json_encoder_start_array(json, signals ? "signals" : "devices");
    for (const struct device *device = devices; device && ok; device = device->next) {
        if (signals) {
            for (const struct signal_entry *signal = device->signals; signal && ok;
                 signal = signal->next) {
                json_encoder_reset(row, 0);
                add_signal(row, device, signal);
                ok = append_row(json, row, &capacity);
            }
        } else {
            json_encoder_reset(row, 0);
            add_device(row, device);
            ok = append_row(json, row, &capacity);
        }
    }
    json_encoder_end_array(json);
    json_encoder_destroy(row);
    return ok;
}

static void add_safety_state(json_encoder_t *json, const twin_reply_t *reply) {
    json_encoder_add_string(json, "safety_state", reply->safety_state == SAFETY_TRIP ? "TRIP" : "RUN");
}

static bool stress_active(void) {
    if (!load_pid) return false;

    pid_t ended;
    do {
        ended = waitpid(load_pid, NULL, WNOHANG);
    } while (ended == -1 && errno == EINTR);
    if (ended == load_pid || (ended == -1 && errno == ECHILD)) load_pid = 0;
    return load_pid != 0;
}

static bool stop_load(void) {
    if (!stress_active()) return true;
    if (kill(load_pid, SIGTERM) == -1 && errno != ESRCH) return false;
    pid_t ended;
    do {
        ended = waitpid(load_pid, NULL, 0);
    } while (ended == -1 && errno == EINTR);
    if (ended == -1 && errno != ECHILD) return false;
    load_pid = 0;
    return true;
}

static int status_response(json_encoder_t *json) {
    twin_reply_t stats;
    if (!refresh_devices(&stats)) return 503;
    add_safety_state(json, &stats);
    json_encoder_add_bool(json, "cpu_stress", stress_active());
    json_encoder_add_int_ll(json, "recovery_count", stats.recovery_count);
    json_encoder_add_double(json, "last_recovery_ms", stats.last_recovery_ms);
    json_encoder_start_object(json, "latency_us");
    json_encoder_add_double(json, "min", stats.min_us);
    json_encoder_add_double(json, "avg", stats.avg_us);
    json_encoder_add_double(json, "p99", stats.p99_us);
    json_encoder_add_double(json, "max", stats.max_us);
    json_encoder_end_object(json);
    return add_tree(json, false) ? 200 : 500;
}

static int control_response(json_encoder_t *json, json_decoder_t *body) {
    bool expect_blocked = false;
    if (json_decoder_push_object(body, NULL, false) == JSON_DECODER_OK) {
        json_decoder_error_t status = json_decoder_get_bool(body, "expect_blocked", &expect_blocked, true);
        json_decoder_reset(body);
        json_decoder_get_status(body, true);
        if (status != JSON_DECODER_OK && status != JSON_DECODER_NOT_FOUND) return 400;
    } else {
        json_decoder_reset(body);
        json_decoder_get_status(body, true);
        return 400;
    }

    twin_req_t req = {.msg_type = expect_blocked ? MSG_TEST_BLOCKED : MSG_ACTUATE};
    const char *path = json_string(body, "path");
    const char *value = json_string(body, "value");
    if (strlen(path) >= sizeof(req.path) || (strcmp(value, "RUN") && strcmp(value, "STOP")))
        return 400;

    twin_reply_t reply;
    refresh_devices(&reply);
    const struct device *device = devices;
    while (device && strcmp(device->path, path)) device = device->next;
    if (!device) return 404;

    char control[PATH_MAX];
    snprintf(control, sizeof(control), "%s/.State.control", device->path);
    if (access(control, F_OK) == -1) return errno == ENOENT ? 404 : 503;
    if (!expect_blocked) {
        strcat(control, "?text"); // The device path has already been checked against req.path.
        int fd = open(control, O_WRONLY | O_NONBLOCK);
        if (fd == -1) return 503;
        char line[sizeof(req.value) + 1];
        int length = snprintf(line, sizeof(line), "%s\n", value);
        ssize_t written = write(fd, line, (size_t)length);
        close(fd);
        if (written != length) return 503;
    }

    strcpy(req.path, path);
    strcpy(req.value, value);
    if (!talk_to_safety(&req, &reply)) return 503;
    if (!reply.ok && strcmp(reply.reason, "INVALID_ARG") == 0) return 400;
    if (reply.ok) await_state_sync(device, value);
    else if (expect_blocked && strcmp(reply.reason, "TRIP_LATCHED") == 0) await_control_sync(device, value);
    json_encoder_add_bool(json, "ok", reply.ok != 0);
    add_safety_state(json, &reply);
    json_encoder_add_string(json, "reason", reply.reason);
    return reply.ok ? 200 : 409;
}

static int fault_response(json_encoder_t *json, json_decoder_t *body) {
    const char *action = json_string(body, "action");
    twin_req_t req = {0};
    if (strcmp(action, "BREACH") == 0) req.msg_type = MSG_BREACH;
    else if (strcmp(action, "RESET") == 0) req.msg_type = MSG_RESET;
    else return 400;

    twin_reply_t reply;
    refresh_devices(&reply);
    if (!talk_to_safety(&req, &reply) || !reply.ok) return 503;
    await_state_sync(NULL, req.msg_type == MSG_BREACH ? "TRIP" : "RUN");
    json_encoder_add_bool(json, "ok", true);
    add_safety_state(json, &reply);
    return 200;
}

static int stress_response(json_encoder_t *json, json_decoder_t *body) {
    bool enabled;
    if (json_decoder_push_object(body, NULL, false) != JSON_DECODER_OK
        || json_decoder_get_bool(body, "enabled", &enabled, false) != JSON_DECODER_OK)
        return 400;

    if (enabled && !stress_active()) {
        char *argv[] = {LOAD_GEN, NULL};
        int error = posix_spawn(&load_pid, LOAD_GEN, NULL, NULL, argv, environ);
        if (error) {
            load_pid = 0;
            if (log_buffer) slog2f(log_buffer, 0, SLOG2_ERROR, "spawn load_gen: %s", strerror(error));
            return 503;
        }
    } else if (!enabled && !stop_load()) {
        return 503;
    }
    json_encoder_add_bool(json, "ok", true);
    json_encoder_add_bool(json, "cpu_stress", enabled);
    return 200;
}

static int route(json_encoder_t *json, const char *method, const char *path, const char *body) {
    if (observe_mode && strcmp(method, "GET") != 0) {
        json_encoder_add_bool(json, "ok", false);
        json_encoder_add_string(json, "reason", "READ_ONLY_OBSERVE_MODE");
        json_encoder_add_string(json, "access_mode", "OBSERVE");
        return 409;
    }
    if (strcmp(method, "GET") == 0) {
        if (strcmp(path, "/api/health") == 0) {
            json_encoder_add_string(json, "status", "ok");
            json_encoder_add_string(json, "target", "QNX_8_0");
            json_encoder_add_string(json, "qpp_mount", TWIN_ROOT);
            json_encoder_add_string(json, "access_mode", access_mode_name());
            return 200;
        }
        if (strcmp(path, "/api/signals") == 0) {
            twin_reply_t stats;
            refresh_devices(&stats);
            json_encoder_add_string(json, "mount", TWIN_ROOT);
            json_encoder_add_string(json, "access_mode", access_mode_name());
            return add_tree(json, true) ? 200 : 500;
        }
        if (strcmp(path, "/api/status") == 0) return status_response(json);
        return 404;
    }
    if (strcmp(method, "POST") != 0) return 405;
    if (strcmp(path, "/api/control") && strcmp(path, "/api/fault") && strcmp(path, "/api/stress"))
        return 404;

    json_decoder_t *request = json_decoder_create();
    if (!request) return 500;
    int status = 400;
    if (json_decoder_parse_json_str(request, body) == JSON_DECODER_OK
        && json_decoder_type(request, NULL) == JSON_TYPE_OBJECT) {
        if (strcmp(path, "/api/control") == 0) status = control_response(json, request);
        else if (strcmp(path, "/api/fault") == 0) status = fault_response(json, request);
        else status = stress_response(json, request);
    }
    json_decoder_destroy(request);
    return status;
}

static bool set_content_length(const char *text, long *length) {
    text += strspn(text, " \t");
    if (*length >= 0 || *text < '0' || *text > '9') return false;
    char *end;
    *length = strtol(text, &end, 10);
    return end[strspn(end, " \t")] == '\0';
}

static int read_request(FILE *client, char method[8], char path[128], char body[MAX_BODY + 1]) {
    char line[MAX_HEADERS + 1], version[16], extra;
    if (!fgets(line, sizeof(line), client)) return 400;
    size_t bytes = strlen(line);
    if (bytes < 2 || strcmp(line + bytes - 2, "\r\n")
        || sscanf(line, "%7s %127s %15s %c", method, path, version, &extra) != 3
        || (strcmp(version, "HTTP/1.0") && strcmp(version, "HTTP/1.1")))
        return 400;
    path[strcspn(path, "?")] = '\0';

    long length = -1;
    for (;;) {
        if (!fgets(line, sizeof(line), client)) return 400;
        size_t size = strlen(line);
        bytes += size;
        if (bytes > MAX_HEADERS || size < 2 || strcmp(line + size - 2, "\r\n")) return 400;
        if (size == 2) break;

        line[size - 2] = '\0';
        char *colon = strchr(line, ':');
        if (!colon || colon == line || strcspn(line, " \t") < (size_t)(colon - line)) return 400;
        *colon = '\0';
        if (strcasecmp(line, "Transfer-Encoding") == 0) return 400;
        if (strcasecmp(line, "Content-Length") == 0 && !set_content_length(colon + 1, &length))
            return 400;
    }

    if (length < 0 && strcmp(method, "POST") == 0) return 411;
    if (length > MAX_BODY) return 413;
    size_t size = length < 0 ? 0 : (size_t)length;
    if (fread(body, 1, size, client) != size || memchr(body, '\0', size)) return 400;
    body[size] = '\0';
    return 200;
}

static bool send_all(int fd, const char *data, size_t length) {
    while (length && !stopping) {
        ssize_t sent = send(fd, data, length, MSG_NOSIGNAL);
        if (sent == -1 && errno == EINTR) continue;
        if (sent <= 0) return false;
        data += sent;
        length -= (size_t)sent;
    }
    return length == 0;
}

static const char *http_reason(int status) {
    switch (status) {
    case 200: return "OK";
    case 400: return "Bad Request";
    case 404: return "Not Found";
    case 405: return "Method Not Allowed";
    case 409: return "Conflict";
    case 411: return "Length Required";
    case 413: return "Content Too Large";
    case 503: return "Service Unavailable";
    default: return "Internal Server Error";
    }
}

static void serve(FILE *client) {
    char method[8], path[128], body[MAX_BODY + 1];
    int status = read_request(client, method, path, body);
    json_encoder_t *json = json_encoder_create();
    const char *response = NULL;
    if (json) {
        if (status == 200) {
            if (json_encoder_reserve_space(json, JSON_CAPACITY) == JSON_ENCODER_OK) {
                json_encoder_start_object(json, NULL);
                status = route(json, method, path, body);
                json_encoder_end_object(json);
            } else {
                status = 500;
            }
        }
        if (status != 200 && status != 409) {
            json_encoder_reset(json, 0);
            json_encoder_start_object(json, NULL);
            json_encoder_add_string(json, "error", http_reason(status));
            json_encoder_end_object(json);
        }
        response = json_encoder_buffer(json);
    }
    if (!response) {
        status = 500;
        response = "{\"error\":\"Internal Server Error\"}";
    }

    size_t length = strlen(response);
    char header[256];
    int size = snprintf(header, sizeof(header),
                        "HTTP/1.1 %d %s\r\nContent-Type: application/json\r\n"
                        "Content-Length: %zu\r\nConnection: close\r\n"
                        "Access-Control-Allow-Origin: *\r\n\r\n",
                        status, http_reason(status), length);
    int fd = fileno(client);
    if (send_all(fd, header, (size_t)size)) send_all(fd, response, length);
    json_encoder_destroy(json);
}

static int listen_http(void) {
    int fd = socket(AF_INET, SOCK_STREAM, 0);
    if (fd == -1) return -1;
    const int reuse = 1;
    struct sockaddr_in address = {
        .sin_family = AF_INET, .sin_port = htons(HTTP_PORT), .sin_addr.s_addr = htonl(INADDR_ANY)
    };
    if (fcntl(fd, F_SETFD, FD_CLOEXEC) != -1
        && setsockopt(fd, SOL_SOCKET, SO_REUSEADDR, &reuse, sizeof(reuse)) != -1
        && bind(fd, (const struct sockaddr *)&address, sizeof(address)) != -1
        && listen(fd, 16) != -1) return fd;

    perror("listen HTTP");
    close(fd);
    return -1;
}

int main(int argc, char **argv) {
    setvbuf(stdout, NULL, _IOLBF, 0);
    for (int i = 1; i < argc; ++i) {
        if (strcmp(argv[i], "--mode") == 0 && i + 1 < argc && strcmp(argv[i + 1], "control") == 0) {
            observe_mode = false;
            ++i;
        } else if (strcmp(argv[i], "--mode") == 0 && i + 1 < argc && strcmp(argv[i + 1], "observe") == 0) {
            ++i;
        } else {
            fprintf(stderr, "usage: qpp_adaptor [--mode observe|control]\n");
            return EXIT_FAILURE;
        }
    }
    struct sigaction action = {.sa_handler = stop};
    sigemptyset(&action.sa_mask);
    if (sigaction(SIGINT, &action, NULL) == -1 || sigaction(SIGTERM, &action, NULL) == -1) {
        perror("sigaction");
        return EXIT_FAILURE;
    }

    slog2_buffer_set_config_t config = {
        .num_buffers = 1, .buffer_set_name = "qpp_adaptor", .verbosity_level = SLOG2_NOTICE,
        .buffer_config = {{.buffer_name = "http", .num_pages = 1}}
    };
    if (slog2_register(&config, &log_buffer, 0) == -1) {
        perror("slog2_register");
        log_buffer = NULL;
    }

    struct pollfd listener = {.fd = listen_http(), .events = POLLIN};
    if (listener.fd == -1) return EXIT_FAILURE;
    twin_reply_t stats;
    refresh_devices(&stats);
    printf("[qpp_adaptor] Listening on 0.0.0.0:%d mode=%s\n", HTTP_PORT, access_mode_name());
    if (log_buffer) slog2f(log_buffer, 0, SLOG2_NOTICE, "Listening on port %d", HTTP_PORT);

    // shortcut: one connection at a time for the loopback demo; use bounded workers for concurrent clients.
    while (!stopping) {
        int ready = poll(&listener, 1, 500);
        if (ready == -1) {
            if (errno == EINTR) continue;
            perror("poll");
            break;
        }
        if (!ready || stopping) continue;
        int fd = accept(listener.fd, NULL, NULL);
        if (fd == -1) continue;
        struct timeval timeout = {.tv_sec = 3};
        FILE *client = NULL;
        if (fcntl(fd, F_SETFD, FD_CLOEXEC) != -1
            && setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &timeout, sizeof(timeout)) != -1
            && setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &timeout, sizeof(timeout)) != -1)
            client = fdopen(fd, "r");
        if (client) {
            serve(client);
            fclose(client);
        } else {
            close(fd);
        }
    }

    close(listener.fd);
    if (safety_coid != -1) name_close(safety_coid);
    clear_devices();
    if (!stop_load()) {
        perror("stop load_gen");
        return EXIT_FAILURE;
    }
    return stopping ? EXIT_SUCCESS : EXIT_FAILURE;
}
