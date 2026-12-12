/*
 * load_gen.c - Multi-core low-priority CPU stress generator for QNX 8.0 determinism testing.
 * Spawns one SCHED_RR prio 9 spinner per online vCPU so all cores hit 100% load while
 * shell (prio 10) stays responsive and SCHED_FIFO safety_ctrl (prio 50) preempts cleanly.
 */
#include <pthread.h>
#include <sched.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

static void *spin(void *unused) {
    (void)unused;
    volatile unsigned long acc = 0;
    while (1) {
        acc++;
    }
    return NULL;
}

int main(void) {
    setvbuf(stdout, NULL, _IOLBF, 0);
    struct sched_param sp = {.sched_priority = 9};
    if (sched_setscheduler(0, SCHED_RR, &sp) == -1) {
        perror("sched_setscheduler(prio 9)");
    }

    long cpus = sysconf(_SC_NPROCESSORS_ONLN);
    if (cpus < 1) cpus = 1;

    pthread_attr_t attr;
    if (cpus > 1 && pthread_attr_init(&attr) == 0) {
        pthread_attr_setinheritsched(&attr, PTHREAD_EXPLICIT_SCHED);
        pthread_attr_setschedpolicy(&attr, SCHED_RR);
        pthread_attr_setschedparam(&attr, &sp);
        for (long i = 1; i < cpus; ++i) {
            pthread_t tid;
            int err = pthread_create(&tid, &attr, spin, NULL);
            if (err != 0) fprintf(stderr, "pthread_create: %s\n", strerror(err));
        }
        pthread_attr_destroy(&attr);
    }

    printf("[load_gen] Saturating %ld vCPU(s) at priority 9...\n", cpus);
    spin(NULL);
    return EXIT_SUCCESS;
}
