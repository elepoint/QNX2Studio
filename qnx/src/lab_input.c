/*
 * lab_input.c - the only writer of /dev/twin/Lab/Conv1/QueueDepth.
 *
 * Usage: lab_input <0..20>
 * Rejects anything that is not a plain base-10 integer in range before it
 * touches QPP, then publishes the value and reads it back.
 */
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#define QUEUE_PATH "/dev/twin/Lab/Conv1/QueueDepth?text"

int main(int argc, char **argv)
{
    if (argc != 2) {
        fprintf(stderr, "usage: lab_input <0..20>\n");
        return 2;
    }
    const char *arg = argv[1];
    size_t n = strlen(arg);
    unsigned value = 0;
    if (n == 0 || n > 2) {
        fprintf(stderr, "lab_input: value must be an integer 0..20\n");
        return 2;
    }
    for (size_t i = 0; i < n; ++i) {
        if (arg[i] < '0' || arg[i] > '9') {
            fprintf(stderr, "lab_input: value must be an integer 0..20\n");
            return 2;
        }
        value = value * 10u + (unsigned)(arg[i] - '0');
    }
    if (value > 20u) {
        fprintf(stderr, "lab_input: value must be an integer 0..20\n");
        return 2;
    }

    const char *path = getenv("QNX2STUDIO_QUEUE_PATH");
    if (!path || !*path) path = QUEUE_PATH;

    char line[16];
    int len = snprintf(line, sizeof line, "%u\n", value);
    int fd = open(path, O_WRONLY);
    if (fd < 0) {
        perror("lab_input: open for write");
        return 3;
    }
    ssize_t w = write(fd, line, (size_t)len);
    close(fd);
    if (w != len) {
        perror("lab_input: write");
        return 3;
    }

    char observed[64] = "";
    fd = open(path, O_RDONLY);
    if (fd >= 0) {
        ssize_t r = read(fd, observed, sizeof observed - 1);
        close(fd);
        if (r < 0) r = 0;
        observed[r] = '\0';
        size_t e = strlen(observed);
        while (e > 0 && (observed[e - 1] == '\n' || observed[e - 1] == '\r')) observed[--e] = '\0';
    }
    printf("{\"ok\":true,\"path\":\"/dev/twin/Lab/Conv1/QueueDepth\",\"queue_depth\":%u,\"observed\":\"%s\"}\n",
           value, observed);
    return 0;
}
