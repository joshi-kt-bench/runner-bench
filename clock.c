/* Effective clock: a chain of dependent adds runs at one add per cycle, so adds/s = Hz. */
#include <stdio.h>
#include <time.h>
int main(void) {
    for (int r = 0; r < 5; r++) {
        struct timespec a, b; unsigned long n = 300000000UL, x = 0;
        clock_gettime(CLOCK_MONOTONIC, &a);
        for (unsigned long i = 0; i < n; i++)
            __asm__ volatile("add $1,%0\n\tadd $1,%0\n\tadd $1,%0\n\tadd $1,%0\n\t"
                             "add $1,%0\n\tadd $1,%0\n\tadd $1,%0\n\tadd $1,%0" : "+r"(x));
        clock_gettime(CLOCK_MONOTONIC, &b);
        double s = (b.tv_sec - a.tv_sec) + (b.tv_nsec - a.tv_nsec) / 1e9;
        printf("%.0f\n", n * 8.0 / s / 1e6);
    }
    return 0;
}
