// 【职责】在自己真实的 32 位 Linux 进程内观察 /proc/self/maps 的空洞，并卸载自有冷缓存。
// 【上下游】384 MiB 是仅需虚拟空间的受控场景，最多实际触碰一页，输出数字而非玩家数据。
// 【不变量】不碰外部映射、不改系统、不固定任意地址；被使用的缓存和场景外不准整理。
// 【修改指南】全进程观察与所拥有窗口分别报告；虚拟保留释放不能声称物理内存下降或真机修复。
#define _GNU_SOURCE
#include <stdint.h>
#include <stdio.h>
#include <sys/mman.h>
#include <sys/resource.h>
#include <unistd.h>
#define MB (1024ull * 1024)
typedef unsigned long long U;
typedef struct {
    unsigned slot, age, distance;
    int pinned, active;
} Asset;
typedef struct {
    U largest, total;
} Gaps;
static int free_region(char* base, unsigned slot) { return munmap(base + slot * 32 * MB, 32 * MB) == 0; }
static void gap(Gaps* g, U size) {
    g->total += size;
    if (size > g->largest) g->largest = size;
}
static Gaps measure(U low, U high) {
    Gaps g = {0, 0};
    U at = low, lo, hi;
    char line[512];
    FILE* f = fopen("/proc/self/maps", "r");
    if (!f) return g;
    while (fgets(line, sizeof(line), f)) {
        if (sscanf(line, "%llx-%llx", &lo, &hi) != 2 || hi <= low) continue;
        if (lo >= high) break;
        if (lo > at) gap(&g, lo - at);
        if (hi > at) at = hi;
    }
    if (at < high) gap(&g, high - at);
    fclose(f);
    return g;
}
static int coldest(Asset* a) {
    int pick = -1;
    for (int i = 0; i < 4; i++) {
        if (!a[i].active || a[i].pinned || a[i].age < 60) continue;
        if (pick < 0 || a[i].age > a[pick].age ||
            (a[i].age == a[pick].age && a[i].distance > a[pick].distance))
            pick = i;
    }
    return pick;
}
static unsigned trim(char* base, Asset* a, int transition) {
    unsigned n = 0;
    if (!transition) return 0;
    const U l = (uintptr_t)base;
    while (measure(l, l + 384 * MB).largest < 256 * MB) {
        const int idx = coldest(a);
        if (idx < 0 || !free_region(base, a[idx].slot)) break;
        a[idx].active = 0;
        n++;
    }
    return n;
}
int main(void) {
    if (sizeof(void*) != 4) return 2;
    char* p = mmap(NULL, 384 * MB, PROT_NONE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    if (p == MAP_FAILED) return 3;
    for (unsigned i = 0; i < 12; i++)
        if (i % 3 != 2 && !free_region(p, i)) return 4;
    Asset a[4] = {{2, 65, 30, 0, 1}, {5, 180, 100, 0, 1}, {8, 160, 80, 0, 1}, {11, 999, 600, 1, 1}};
    char* pinned = p + 11 * 32 * MB;
    if (mprotect(pinned, 4096, PROT_READ | PROT_WRITE)) return 5;
    pinned[0] = 37;
    const U base = (uintptr_t)p;
    Gaps before = measure(base, base + 384 * MB), process = measure(65536, 0xffff0000ull);
    unsigned refused = trim(p, a, 0);
    unsigned actual = trim(p, a, 1);
    Gaps after = measure(base, base + 384 * MB);
    struct rusage u = {0};
    getrusage(RUSAGE_SELF, &u);
    printf(
        "{\"pointer_bits\":32,\"region_bytes\":%llu,\"before_largest\":%llu,\"before_total\":%llu,"
        "\"after_largest\":%llu,\"after_total\":%llu,\"whole_64k_to_ffff0000_largest_before\":%llu,"
        "\"whole_observed_gap_total\":%llu,\"live_evictions\":%u,\"loading_evictions\":%u,"
        "\"pinned_marker\":%d,\"maxrss_kib\":%ld}\n",
        384 * MB, before.largest, before.total, after.largest, after.total, process.largest,
        process.total, refused, actual, (int)pinned[0], u.ru_maxrss);
    int good = before.largest == 64 * MB && after.largest == 256 * MB && !refused && actual == 2 &&
               pinned[0] == 37;
    for (int i = 0; i < 4; i++)
        if (a[i].active && !free_region(p, a[i].slot)) return 6;
    return good ? 0 : 7;
}
