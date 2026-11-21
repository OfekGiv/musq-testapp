/* The responder's busy_wait_cycles (src/work.hpp), copied: while (rdtsc - start < cycles) pause.
 * Mean TSC cycles per call for each --work fixed:<ns> of the sweep, 2.4 GHz TSC.
 *   gcc -O2 -o spin_cost spin_cost.c && taskset -c 10 ./spin_cost > ../spin-cost.csv  (an idle core) */
#include <stdio.h>
#include <stdint.h>
#include <x86intrin.h>
static inline void spin(uint64_t cycles) {
    const uint64_t start = __rdtsc();
    while (__rdtsc() - start < cycles)
        _mm_pause();
}
int main(void) {
    const double ghz = 2.4;
    const int n = 2000000;
    printf("ns,req_cycles,mean_cycles,mean_ns\n");
    for (int ns = 0; ns <= 200; ns += 10) {
        uint64_t c = (uint64_t)(ns * ghz);
        uint64_t t0 = __rdtsc();
        for (int i = 0; i < n; i++) spin(c);
        uint64_t t1 = __rdtsc();
        double m = (double)(t1 - t0) / n;
        printf("%d,%lu,%.1f,%.1f\n", ns, c, m, m / ghz);
    }
    /* one pause and one rdtsc alone */
    uint64_t t0 = __rdtsc();
    for (int i = 0; i < n; i++) _mm_pause();
    uint64_t t1 = __rdtsc();
    fprintf(stderr, "pause alone: %.1f cycles\n", (double)(t1 - t0) / n);
    t0 = __rdtsc(); volatile uint64_t x = 0;
    for (int i = 0; i < n; i++) x += __rdtsc();
    t1 = __rdtsc();
    fprintf(stderr, "rdtsc alone: %.1f cycles\n", (double)(t1 - t0) / n);
    return 0;
}
