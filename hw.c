/* Micro-probes for shared-host contention. All results on the calling CPU.
 *   hw pair            -> adds/ns of the register-only test (run pinned, alone or beside another copy)
 *   hw rounds <n>      -> n lines "clockMHz thru_adds_per_ns l3_ns mem_ns", buffers built once
 *   hw quick           -> one line "clockMHz thru_adds_per_ns l3_ns"
 *   hw bw <MiB>        -> best memcpy GB/s
 * clock: dependent adds, 1 per cycle (not valid on Intel cores that fold add chains; use 7-Zip's).
 * thru: 8 independent add chains in registers; drops when another thread shares the physical core.
 * l3/mem: random pointer chase over 8 MiB / 256 MiB.                                              */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
static double now(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return t.tv_sec + t.tv_nsec / 1e9; }
static double clk(void) {
    unsigned long n = 100000000UL, x = 0; double t = now();
    for (unsigned long i = 0; i < n; i++)
        __asm__ volatile("add $1,%0\n\tadd $1,%0\n\tadd $1,%0\n\tadd $1,%0\n\t"
                         "add $1,%0\n\tadd $1,%0\n\tadd $1,%0\n\tadd $1,%0" : "+r"(x));
    return n * 8.0 / (now() - t) / 1e6;
}
static double thru(void) {
    unsigned long n = 300000000UL, a = 0, b = 0, c = 0, d = 0, e = 0, f = 0, g = 0, h = 0; double t = now();
    for (unsigned long i = 0; i < n; i++)
        __asm__ volatile("add $1,%0\n\tadd $1,%1\n\tadd $1,%2\n\tadd $1,%3\n\t"
                         "add $1,%4\n\tadd $1,%5\n\tadd $1,%6\n\tadd $1,%7"
                         : "+r"(a), "+r"(b), "+r"(c), "+r"(d), "+r"(e), "+r"(f), "+r"(g), "+r"(h));
    return n * 8.0 / (now() - t) / 1e9;
}
static unsigned long long rs = 88172645463325252ULL;
static unsigned long long rnd(void) { rs ^= rs << 13; rs ^= rs >> 7; rs ^= rs << 17; return rs; }
static size_t *chain(size_t mib) {   /* one random cycle through the whole buffer */
    size_t n = mib * 1048576 / sizeof(size_t), i, j, k; size_t *o = malloc(n * sizeof(size_t)), *p = malloc(n * sizeof(size_t));
    if (!o || !p) exit(1);
    for (i = 0; i < n; i++) o[i] = i;
    for (i = n - 1; i > 0; i--) { j = rnd() % (i + 1); k = o[i]; o[i] = o[j]; o[j] = k; }
    for (i = 0; i < n; i++) p[o[i]] = o[(i + 1) % n];
    free(o); return p;
}
static double lat(size_t *p, size_t loads) {
    size_t cur = 0; double t = now();
    for (size_t i = 0; i < loads; i++) cur = p[cur];
    return (now() - t) * 1e9 / loads + (cur == (size_t)-1);
}
int main(int argc, char **argv) {
    const char *m = argc > 1 ? argv[1] : "quick";
    if (!strcmp(m, "pair")) { printf("%.2f\n", thru()); return 0; }
    if (!strcmp(m, "quick")) { size_t *l3 = chain(8); lat(l3, 1000000); printf("%.0f %.2f %.1f\n", clk(), thru(), lat(l3, 10000000)); return 0; }
    if (!strcmp(m, "rounds")) {
        int n = argc > 2 ? atoi(argv[2]) : 6; size_t *l3 = chain(8), *mem = chain(256);
        lat(l3, 1000000); lat(mem, 1000000);
        for (int r = 0; r < n; r++) { printf("%.0f %.2f %.1f %.1f\n", clk(), thru(), lat(l3, 10000000), lat(mem, 3000000)); fflush(stdout); }
        return 0;
    }
    if (!strcmp(m, "bw")) {
        size_t sz = (size_t)(argc > 2 ? atol(argv[2]) : 256) * 1048576; char *s = malloc(sz), *d = malloc(sz); double best = 0;
        if (!s || !d) return 1;
        memset(s, 1, sz); memset(d, 0, sz);
        for (int r = 0; r < 5; r++) { double t = now(); memcpy(d, s, sz); double g = 2.0 * sz / (now() - t) / 1e9; if (g > best) best = g; }
        printf("%.1f\n", best + (d[sz - 1] == 7)); return 0;
    }
    return 2;
}
