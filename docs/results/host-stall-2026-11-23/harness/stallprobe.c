/* Pin to a CPU, spin on the TSC, and print every gap between two reads above a threshold: a time the CPU was
 * not running this loop (interrupt, SMI, kernel work). Usage: stallprobe <cpu> <seconds> <threshold_us> */
#define _GNU_SOURCE
#include <sched.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <time.h>
#include <x86intrin.h>

static double now_s(void)
{
    struct timespec ts;
    clock_gettime(CLOCK_REALTIME, &ts);
    return ts.tv_sec + ts.tv_nsec / 1e9;
}

int main(int argc, char **argv)
{
    int cpu = atoi(argv[1]);
    double secs = atof(argv[2]), thr_us = atof(argv[3]);
    cpu_set_t set;
    CPU_ZERO(&set);
    CPU_SET(cpu, &set);
    if (sched_setaffinity(0, sizeof(set), &set) != 0) {
        perror("sched_setaffinity");
        return 1;
    }
    /* TSC rate over 200 ms */
    double t0 = now_s();
    uint64_t c0 = __rdtsc();
    while (now_s() - t0 < 0.2)
        ;
    double hz = (double)(__rdtsc() - c0) / (now_s() - t0);
    uint64_t thr = (uint64_t)(thr_us * hz / 1e6), end = __rdtsc() + (uint64_t)(secs * hz);
    uint64_t prev = __rdtsc(), n = 0, worst = 0;
    printf("cpu %d: tsc %.0f Hz, threshold %.0f us, %g s\n", cpu, hz, thr_us, secs);
    fflush(stdout);
    for (;;) {
        uint64_t t = __rdtsc();
        if (t - prev > thr) {
            double w = now_s();
            time_t sec = (time_t)w;
            struct tm tm;
            localtime_r(&sec, &tm);
            printf("cpu %d %02d:%02d:%02d.%06d gap %.1f us\n", cpu, tm.tm_hour, tm.tm_min, tm.tm_sec,
                   (int)((w - sec) * 1e6), (double)(t - prev) * 1e6 / hz);
            fflush(stdout);
            n++;
            if (t - prev > worst)
                worst = t - prev;
            t = __rdtsc();
        }
        prev = t;
        if (t > end)
            break;
    }
    printf("cpu %d: done, %lu gaps above the threshold, longest %.1f us\n", cpu, (unsigned long)n, (double)worst * 1e6 / hz);
    return 0;
}
