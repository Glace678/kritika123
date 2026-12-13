#include "ultra.h"
#include <algorithm>
#include <cassert>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <new>
#include <vector>
#ifdef _WIN32
#include <malloc.h>
#endif
static size_t allocations = 0;
void *operator new(std::size_t n)
{
    ++allocations;
    if (void *result = std::malloc(n))
    {
        return result;
    }
    throw std::bad_alloc{};
}
void *operator new(std::size_t n, std::align_val_t alignment)
{
    ++allocations;
    size_t a = size_t(alignment);
#ifdef _WIN32
    void *p = _aligned_malloc((n + a - 1) / a * a, a);
#else
    void *p = std::aligned_alloc(a, (n + a - 1) / a * a);
#endif
    if (p)
    {
        return p;
    }
    throw std::bad_alloc{};
}
void operator delete(void *p) noexcept
{
    std::free(p);
}
void operator delete(void *p, std::size_t) noexcept
{
    std::free(p);
}
void operator delete(void *p, std::align_val_t) noexcept
{
#ifdef _WIN32
    _aligned_free(p);
#else
    std::free(p);
#endif
}
void operator delete(void *p, std::size_t, std::align_val_t) noexcept
{
#ifdef _WIN32
    _aligned_free(p);
#else
    std::free(p);
#endif
}
int main(int argc, char **argv)
{
    int runs = argc > 1 ? std::atoi(argv[1]) : 500;
    for (int i = 0; i < 1000; ++i)
    {
        float pos = 0, d = (i % 2 ? 1.f : -1.f), r = .01f + .002f * (i % 81);
        float start = -d * (.23f + .36f * (i % 109) / 109.f);
        assert(kpu_wall(start, 100.f * d, r, &pos) == 1 && pos * d <= -.025f - r + .000002f);
    }
    void *obj = kpu_create(6326);
    assert(kpu_live() == 1);
    using Clock = std::chrono::steady_clock;
    std::vector<double> time(runs);
    auto before = allocations;
    for (int i = 0; i < runs; i++)
    {
        auto a = Clock::now();
        assert(kpu_step(obj));
        time[i] = std::chrono::duration<double, std::milli>(Clock::now() - a).count();
        if (i % 100 == 0)
        {
            assert(kpu_valid(obj));
        }
    }
    assert(kpu_valid(obj));
    auto added = allocations - before;
    std::sort(time.begin(), time.end());
    std::printf("wall PASS 1000/1000; %d ticks: new=%zu mean=%.4f p50=%.4f p99=%.4f max=%.4f\n", runs,
                added, double(kpu_metric(obj, 1)) / runs / 1e6, time[runs / 2], time[runs * 99 / 100],
                time.back());
    for (int i = 2; i <= 18; ++i)
    {
        std::printf("%d:%llu ", i, (unsigned long long)kpu_metric(obj, i));
    }

    std::puts("");
    assert(!added);
    kpu_release(obj);
    assert(!kpu_live());
}
