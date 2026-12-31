// 【职责】回归验证 FrameArena 代际递增、ASan/调试字节毒化、对齐溢出回绕与 OOM 守卫。
// 【上下游】直接测试 arena.hpp 与 arena_api.h；独立可执行文件，不依赖外部游戏数据或进程。
// 【不变量】单线程确定性断言；ASan 死亡测试在隔离 fork 子进程中执行，不污染主进程状态。
// 【修改指南】运行 `make test-asan` 与 `make test-debug-poison` 验证两种毒化模式与全部边界条件。
#include <array>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <limits>
#include <new>
#include <string>

#if defined(__unix__) || defined(__APPLE__)
#include <sys/wait.h>
#include <unistd.h>
#endif

#include "arena.hpp"
#include "arena_api.h"

namespace {

static_assert(sizeof(P18JobFacts) == 40, "P18JobFacts must remain 40 bytes");

void require(bool ok, const char* msg) {
    if (!ok) {
        std::fprintf(stderr, "[FAIL] %s\n", msg);
        std::exit(2);
    }
}

void test_epoch_increment() {
    p18::jobs::FrameArena arena;
    require(arena.bank_epoch(0) == 0 && arena.bank_epoch(1) == 0, "initial epochs must be 0");

    arena.begin(0);
    require(arena.current_epoch() == 1 && arena.bank_epoch(0) == 1, "frame 0 epoch == 1");

    arena.begin(1);
    require(arena.current_epoch() == 1 && arena.bank_epoch(1) == 1, "frame 1 epoch == 1");

    arena.begin(2);
    require(arena.current_epoch() == 2 && arena.bank_epoch(0) == 2, "frame 2 epoch == 2");

    arena.begin(3);
    require(arena.current_epoch() == 2 && arena.bank_epoch(1) == 2, "frame 3 epoch == 2");

    arena.begin(4);
    require(arena.current_epoch() == 3 && arena.bank_epoch(0) == 3, "frame 4 epoch == 3");
}

void test_oom_and_alignment_overflow() {
    p18::jobs::FrameArena arena;
    arena.begin(0);

    const std::size_t cap = p18::jobs::FrameArena::bank_capacity();
    const std::size_t max_sz = (std::numeric_limits<std::size_t>::max)();

    require(arena.get(0) == nullptr, "get(0) must return nullptr");
    require(arena.get(max_sz) == nullptr, "get(SIZE_MAX) must return nullptr");
    require(arena.get(max_sz - 63) == nullptr, "get(SIZE_MAX - 63) must return nullptr");
    require(arena.get_aligned(16, 0) == nullptr, "align 0 must return nullptr");
    require(arena.get_aligned(16, 3) == nullptr, "non-pow2 align 3 must return nullptr");
    require(arena.get_aligned(16, 128) == nullptr, "align 128 > 64 must return nullptr");
    require(arena.get_aligned(0, 16) == nullptr, "size 0 with align 16 must return nullptr");
    require(arena.get_aligned(max_sz, 64) == nullptr, "get_aligned(SIZE_MAX, 64) must return nullptr");
    require(arena.used() == 0 && arena.water() == 0, "failed allocs must not mutate used or high");

    for (std::size_t align : {std::size_t(1), std::size_t(2), std::size_t(4), std::size_t(8),
                              std::size_t(16), std::size_t(32), std::size_t(64)}) {
        void* p = arena.get_aligned(7, align);
        require(p != nullptr, "valid alignment alloc must succeed");
        require((reinterpret_cast<std::uintptr_t>(p) & (align - 1)) == 0, "pointer alignment mismatch");
    }

    arena.begin(1);
    require(arena.get_aligned(cap - 10, 1) != nullptr, "near-capacity alloc must succeed");
    const std::size_t used_before = arena.used();
    const std::size_t high_before = arena.water();
    require(arena.get_aligned(1, 64) == nullptr, "pad + n exceeding capacity must return nullptr");
    require(arena.used() == used_before && arena.water() == high_before,
            "failed padded alloc must preserve used and high");

    arena.begin(2);
    require(arena.get(cap) != nullptr, "exact full capacity alloc must succeed");
    require(arena.get(1) == nullptr, "alloc 1 byte after full must return nullptr");
    require(arena.get_aligned(1, 1) == nullptr, "aligned alloc 1 byte after full must return nullptr");
    require(arena.used() == cap && arena.water() == cap, "full capacity state must remain consistent");
}

void test_api_diagnostics() {
    require(p18_jobs_last_error(nullptr) == P18_JOBS_ERR_INVALID_ARG, "null handle error");

    void* h = p18_jobs_create(1);
    require(h != nullptr, "create 1-lane runtime");

    std::array<double, 6> ray{-3.0, 0.0, 1.0, 3.0, 0.0, 1.0};
    std::array<uint32_t, 1> mask{};
    P18JobFacts facts{sizeof(P18JobFacts), 0, 0, 0, 0, 0, 0};

    require(p18_jobs_rays(h, ray.data(), 1, 64, mask.data(), &facts) == 0, "unready scene must fail");
    require(p18_jobs_last_error(h) == P18_JOBS_ERR_NOT_READY, "expected NOT_READY");
    require(facts.frame == 0, "frame must not advance on NOT_READY");

    require(p18_jobs_rays(h, ray.data(), 1, 32, mask.data(), &facts) == 0, "invalid grain must fail");
    require(p18_jobs_last_error(h) == P18_JOBS_ERR_INVALID_ARG, "expected INVALID_ARG");

    const double xyz[] = {0, -2, 0, 0, 2, 0, 0, 2, 8, 0, -2, 8};
    const uint32_t faces[] = {0, 1, 2, 0, 0, 0, 2, 3, 0, 0};
    require(p18_jobs_scene(h, xyz, 4, faces, 2) == 1, "valid scene must load");
    require(p18_jobs_last_error(h) == P18_JOBS_OK, "expected OK after scene");

    require(p18_jobs_rays(h, ray.data(), 1, 64, mask.data(), &facts) == 1, "valid ray batch must pass");
    require(p18_jobs_last_error(h) == P18_JOBS_OK, "expected OK after rays");
    require(facts.frame == 1 && mask[0] == 1u, "frame incremented and ray hit wall");

    p18_jobs_destroy(h);
}

#if P18_ARENA_HAS_ASAN
#if defined(__unix__) || defined(__APPLE__)
void assert_asan_use_after_poison_death(const unsigned char* ptr) {
    int pipefd[2]{-1, -1};
    require(pipe(pipefd) == 0, "pipe creation for ASan death test");
    pid_t pid = fork();
    require(pid >= 0, "fork for ASan death test");
    if (pid == 0) {
        close(pipefd[0]);
        dup2(pipefd[1], STDERR_FILENO);
        close(pipefd[1]);
        volatile unsigned char leak = *ptr;
        (void)leak;
        _exit(0);
    }
    close(pipefd[1]);
    std::string report;
    char buf[512];
    for (;;) {
        ssize_t got = read(pipefd[0], buf, sizeof(buf));
        if (got <= 0) {
            break;
        }
        report.append(buf, static_cast<std::size_t>(got));
    }
    close(pipefd[0]);
    int status = 0;
    require(waitpid(pid, &status, 0) == pid, "waitpid for ASan death test");
    const bool died = (WIFEXITED(status) && WEXITSTATUS(status) != 0) || WIFSIGNALED(status);
    require(died, "dereferencing recycled arena pointer must terminate under ASan");
    require(report.find("use-after-poison") != std::string::npos,
            "ASan report must identify use-after-poison");
}
#endif

void test_asan_poison_and_death() {
    p18::jobs::FrameArena arena;
    arena.begin(0);
    auto* p0 = static_cast<unsigned char*>(arena.get(32));
    require(p0 != nullptr, "bank 0 alloc");
    std::memset(p0, 0x5a, 32);
    require(__asan_address_is_poisoned(p0) == 0, "live allocation must be unpoisoned");
    require(__asan_address_is_poisoned(p0 + 32) != 0, "unallocated tail must stay poisoned");

    arena.begin(1);
    require(__asan_address_is_poisoned(p0) == 0, "bank 0 still valid during frame 1");

    arena.begin(2);
    require(arena.current_epoch() == 2, "bank 0 epoch incremented on recycle");
    require(__asan_address_is_poisoned(p0) != 0, "old pointer must be ASan-poisoned after recycle");

#if defined(__unix__) || defined(__APPLE__)
    assert_asan_use_after_poison_death(p0);
#endif

    alignas(p18::jobs::FrameArena) std::byte raw[sizeof(p18::jobs::FrameArena)];
    auto* placed = new (raw) p18::jobs::FrameArena();
    placed->begin(0);
    placed->~FrameArena();
    require(__asan_address_is_poisoned(raw) == 0, "destructor must unpoison bank memory");
}
#elif defined(P18_ARENA_DEBUG_POISON)
void test_debug_byte_poison() {
    p18::jobs::FrameArena arena;
    arena.begin(0);
    const std::uint64_t e0 = arena.current_epoch();
    auto* p0 = static_cast<unsigned char*>(arena.get(32));
    require(p0 != nullptr, "bank 0 alloc");
    std::memset(p0, 0x5a, 32);

    arena.begin(1);
    arena.begin(2);
    require(arena.current_epoch() > e0, "bank 0 epoch must strictly increase on recycle");

    const volatile unsigned char* probe = p0;
    for (std::size_t i = 0; i < 32; ++i) {
        require(probe[i] == 0xDD, "recycled region must be filled with 0xDD under P18_ARENA_DEBUG_POISON");
    }
}
#endif

}  // namespace

int main() {
    test_epoch_increment();
    test_oom_and_alignment_overflow();
    test_api_diagnostics();
#if P18_ARENA_HAS_ASAN
    test_asan_poison_and_death();
    std::printf("[PASS] l169_arena_uaf_test (ASan+UBSan)\n");
#elif defined(P18_ARENA_DEBUG_POISON)
    test_debug_byte_poison();
    std::printf("[PASS] l169_arena_uaf_test (P18_ARENA_DEBUG_POISON)\n");
#else
    std::printf("[PASS] l169_arena_uaf_test (Release)\n");
#endif
    return 0;
}
