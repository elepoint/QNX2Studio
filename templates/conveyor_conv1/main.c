/*
 * main.c - fixed harness for the Conv1 lab app (provided by the template).
 *
 * One execution: read QueueDepth once, validate it, call choose_speed_pct()
 * from control.c, write TargetSpeedPct once, read it back, print one JSON line.
 *
 * Exit codes: 0 ok, 2 input unpublished, 3 input invalid, 4 output out of
 * range, 5 output write failed, 64 bad command line.
 */
#include <ctype.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#ifndef O_BINARY
#define O_BINARY 0
#endif

#define DEFAULT_IN "/dev/twin/Lab/Conv1/QueueDepth?text"
#define DEFAULT_OUT "/dev/twin/Lab/Conv1/TargetSpeedPct?text"
#define QUEUE_MAX 20u
#define SPEED_MAX 100u

unsigned choose_speed_pct(unsigned queue_depth);

static const char *run_id = "";
static const char *build_id = "";

static int safe_id(const char *s)
{
    size_t n = strlen(s);
    if (n == 0 || n > 64) return 0;
    for (size_t i = 0; i < n; ++i) {
        if (!isalnum((unsigned char)s[i]) && s[i] != '-' && s[i] != '_') return 0;
    }
    return 1;
}

static int fail(int code, const char *stage, const char *reason, int has_input, unsigned queue_depth,
                int has_target, unsigned target)
{
    printf("\n{\"ok\":false,\"run_id\":\"%s\",\"build_id\":\"%s\",\"error_stage\":\"%s\","
           "\"reason\":\"%s\"", run_id, build_id, stage, reason);
    if (has_input) printf(",\"input_queue_depth\":%u", queue_depth);
    if (has_target) printf(",\"decision_target_speed_pct\":%u", target);
    printf(",\"write_ok\":false}\n");
    return code;
}

/* Read the whole value in one call (QPP text reads must be single-shot). */
static int read_text(const char *path, char *buf, size_t cap)
{
    int fd = open(path, O_RDONLY | O_BINARY);
    if (fd < 0) return -1;
    ssize_t n = read(fd, buf, cap - 1);
    close(fd);
    if (n < 0) return -1;
    buf[n] = '\0';
    size_t end = strlen(buf);
    while (end > 0 && (buf[end - 1] == '\n' || buf[end - 1] == '\r' || buf[end - 1] == ' ')) {
        buf[--end] = '\0';
    }
    return 0;
}

static int parse_queue(const char *text, unsigned *out)
{
    size_t n = strlen(text);
    if (n == 0 || n > 2) return 0;
    unsigned v = 0;
    for (size_t i = 0; i < n; ++i) {
        if (text[i] < '0' || text[i] > '9') return 0;
        v = v * 10u + (unsigned)(text[i] - '0');
    }
    if (v > QUEUE_MAX) return 0;
    *out = v;
    return 1;
}

int main(int argc, char **argv)
{
    const char *in_path = DEFAULT_IN;
    const char *out_path = DEFAULT_OUT;
    if ((argc - 1) % 2 != 0) {
        fprintf(stderr, "usage: app --run-id ID --build-id ID [--in PATH --out PATH]\n");
        return 64;
    }
    for (int i = 1; i < argc; i += 2) {
        if (strcmp(argv[i], "--run-id") == 0) run_id = argv[i + 1];
        else if (strcmp(argv[i], "--build-id") == 0) build_id = argv[i + 1];
        else if (strcmp(argv[i], "--in") == 0) in_path = argv[i + 1];
        else if (strcmp(argv[i], "--out") == 0) out_path = argv[i + 1];
        else return 64;
    }
    if (!safe_id(run_id) || !safe_id(build_id)) {
        fprintf(stderr, "usage: app --run-id ID --build-id ID [--in PATH --out PATH]\n");
        return 64;
    }

    char text[64];
    if (read_text(in_path, text, sizeof text) != 0) return fail(2, "input_read", "INPUT_READ_FAILED", 0, 0, 0, 0);
    if (text[0] == '\0') return fail(2, "input_read", "INPUT_UNPUBLISHED", 0, 0, 0, 0);

    unsigned queue_depth = 0;
    if (!parse_queue(text, &queue_depth)) return fail(3, "input_validate", "INVALID_INPUT", 0, 0, 0, 0);

    unsigned target = choose_speed_pct(queue_depth);
    if (target > SPEED_MAX) return fail(4, "decision", "OUTPUT_OUT_OF_RANGE", 1, queue_depth, 1, target);

    int flags = O_WRONLY | O_BINARY;
#ifdef QNX2STUDIO_MOCK_IO
    flags |= O_CREAT | O_TRUNC;
#endif
    char line[16];
    int len = snprintf(line, sizeof line, "%u\n", target);
    int fd = open(out_path, flags, 0666);
    if (fd < 0) return fail(5, "output_write", "WRITE_FAILED", 1, queue_depth, 1, target);
    ssize_t w = write(fd, line, (size_t)len);
    close(fd);
    if (w != len) return fail(5, "output_write", "WRITE_FAILED", 1, queue_depth, 1, target);

    char observed[64];
    if (read_text(out_path, observed, sizeof observed) != 0) observed[0] = '\0';
    printf("\n{\"ok\":true,\"run_id\":\"%s\",\"build_id\":\"%s\",\"input_queue_depth\":%u,"
           "\"decision_target_speed_pct\":%u,\"write_ok\":true,\"observed_target_speed_pct\":\"%s\"}\n",
           run_id, build_id, queue_depth, target, observed);
    return 0;
}
