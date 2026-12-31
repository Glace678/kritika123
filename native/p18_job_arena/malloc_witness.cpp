// 【职责】仅链接入独立测试可执行文件，统计其可见的 C 堆边界和 C++ 分配。
// 【上下游】帧开始后 arm/stop；不注入其他程序、不能代表进程外、系统或 GPU 的分配。
// 【不变量】统计不打印、不分配；不通过关闭系统防护获得结果。
// 【修改指南】GNU --wrap 只截获已链接目标的符号引用；报告必须明确覆盖范围。
#include <atomic>
#include <cstdlib>
#include <new>
static std::atomic_bool armed{};
static std::atomic<unsigned long long> events{};
static void mark() {
    if (armed.load(std::memory_order_relaxed)) {
      events.fetch_add(1, std::memory_order_relaxed);
    }
}
extern "C" void p18_alloc_watch(int on) {
    if (on) {
      events.store(0);
    }
    armed.store(on != 0);
}
extern "C" unsigned long long p18_alloc_events() { return events.load(); }
extern "C" {
void* __real_malloc(size_t);
void* __real_calloc(size_t, size_t);
void* __real_realloc(void*, size_t);
void __real_free(void*);
#ifdef _WIN32
void* __real__aligned_malloc(size_t, size_t);
void __real__aligned_free(void*);
#else
void* __real_aligned_alloc(size_t, size_t);
int __real_posix_memalign(void**, size_t, size_t);
#endif
void* __wrap_malloc(size_t n) {
    mark();
    return __real_malloc(n);
}
void* __wrap_calloc(size_t n, size_t s) {
    mark();
    return __real_calloc(n, s);
}
void* __wrap_realloc(void* p, size_t n) {
    mark();
    return __real_realloc(p, n);
}
void __wrap_free(void* p) {
    mark();
    __real_free(p);
}
#ifdef _WIN32
void* __wrap__aligned_malloc(size_t n, size_t a) {
    mark();
    return __real__aligned_malloc(n, a);
}
void __wrap__aligned_free(void* p) {
    mark();
    __real__aligned_free(p);
}
#else
void* __wrap_aligned_alloc(size_t a, size_t n) {
    mark();
    return __real_aligned_alloc(a, n);
}
int __wrap_posix_memalign(void** p, size_t a, size_t n) {
    mark();
    return __real_posix_memalign(p, a, n);
}
#endif
}
static void* alloc_unaligned(size_t n) noexcept {
    mark();
    return __real_malloc(n ? n : 1);
}
static void* alloc_aligned(size_t n, std::align_val_t a) noexcept {
    mark();
    size_t align = static_cast<size_t>(a);
    if (align == 0 || (align & (align - 1)) != 0) {
      return nullptr;
    }
    if (align < sizeof(void*)) {
      align = sizeof(void*);
    }
#ifdef _WIN32
    return __real__aligned_malloc(n ? n : 1, align);
#else
    void* p = nullptr;
    if (__real_posix_memalign(&p, align, n ? n : 1) == 0) {
      return p;
    }
    return nullptr;
#endif
}
static void release_aligned(void* p) noexcept {
#ifdef _WIN32
    mark();
    __real__aligned_free(p);
#else
    ::operator delete(p);
#endif
}
void* operator new(size_t n) {
    if (void* p = alloc_unaligned(n)) {
      return p;
    }
    throw std::bad_alloc();
}
void* operator new[](size_t n) { return ::operator new(n); }
void* operator new(size_t n, const std::nothrow_t&) noexcept { return alloc_unaligned(n); }
void* operator new[](size_t n, const std::nothrow_t&) noexcept {
    return ::operator new(n, std::nothrow);
}
void operator delete(void* p) noexcept {
    mark();
    __real_free(p);
}
void operator delete[](void* p) noexcept { ::operator delete(p); }
void operator delete(void* p, size_t) noexcept { ::operator delete(p); }
void operator delete[](void* p, size_t) noexcept { ::operator delete(p); }
void operator delete(void* p, const std::nothrow_t&) noexcept { ::operator delete(p); }
void operator delete[](void* p, const std::nothrow_t&) noexcept { ::operator delete(p); }
void* operator new(size_t n, std::align_val_t a) {
    if (void* p = alloc_aligned(n, a)) {
      return p;
    }
    throw std::bad_alloc();
}
void* operator new[](size_t n, std::align_val_t a) { return ::operator new(n, a); }
void* operator new(size_t n, std::align_val_t a, const std::nothrow_t&) noexcept {
    return alloc_aligned(n, a);
}
void* operator new[](size_t n, std::align_val_t a, const std::nothrow_t&) noexcept {
    return ::operator new(n, a, std::nothrow);
}
void operator delete(void* p, std::align_val_t) noexcept { release_aligned(p); }
void operator delete[](void* p, std::align_val_t) noexcept { release_aligned(p); }
void operator delete(void* p, size_t, std::align_val_t) noexcept { release_aligned(p); }
void operator delete[](void* p, size_t, std::align_val_t) noexcept { release_aligned(p); }
void operator delete(void* p, std::align_val_t, const std::nothrow_t&) noexcept {
    release_aligned(p);
}
void operator delete[](void* p, std::align_val_t, const std::nothrow_t&) noexcept {
    release_aligned(p);
}
