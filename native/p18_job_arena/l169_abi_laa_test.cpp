// 【职责】回归验证跨 ABI 结构体尺寸对齐契约、>2 GiB 无符号地址推进与自采样边界行为。
// 【上下游】直接链接 address.cpp 与 C ABI 头文件，不依赖 Win32 实机或 32 位 multilib libc。
// 【不变量】全过程无状态、无外部进程访问，在 ASan+UBSan 下零未定义行为。
// 【修改指南】验证方式：make -j2 sanitize && ./l169_abi_laa_test。
#include <algorithm>
#include <array>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <limits>

#include "address_api.h"
#include "arena_api.h"

namespace {
using U = std::uint64_t;

void require(bool ok, const char* msg) {
    if (!ok) {
        std::fprintf(stderr, "l169_abi_laa_test failed: %s\n", msg);
        std::exit(1);
    }
}

struct MockRegion {
    U base;
    U size;
    bool is_free;
};

struct FreeSummary {
    U largest_free;
    U total_free;
    unsigned steps;
};

// Mirrors address.cpp's unsigned 64-bit address-space walk so >2 GiB / 4 GiB LAA
// boundaries can be verified deterministically under ASan+UBSan on any host.
FreeSummary walk_unsigned_ranges(U start, U max_inclusive, const MockRegion* regions,
                                 std::size_t count) {
    FreeSummary out{0, 0, 0};
    U at = start;
    const U end = max_inclusive + 1u;
    std::size_t idx = 0;
    while (at < end && idx < count) {
        const MockRegion& r = regions[idx++];
        const U next = std::min(end, r.base + r.size);
        if (next <= at) {
            break;
        }
        if (r.is_free) {
            const U span = next - at;
            out.largest_free = std::max(out.largest_free, span);
            out.total_free += span;
        }
        at = next;
        ++out.steps;
    }
    return out;
}

U safe_rss_bytes(int scanned, unsigned long long pages, long page_size) {
    if (scanned != 2 || page_size <= 0) {
        return 0;
    }
    const U page_bytes = static_cast<U>(page_size);
    const U page_count = static_cast<U>(pages);
    if (page_count > std::numeric_limits<U>::max() / page_bytes) {
        return 0;
    }
    return page_count * page_bytes;
}

void verify_abi_layout() {
    require(sizeof(P18Address) == 40, "sizeof(P18Address)");
    require(offsetof(P18Address, bytes) == 0, "P18Address::bytes");
    require(offsetof(P18Address, pointer_bits) == 4, "P18Address::pointer_bits");
    require(offsetof(P18Address, free_known) == 8, "P18Address::free_known");
    require(offsetof(P18Address, executable_laa) == 12, "P18Address::executable_laa");
    require(offsetof(P18Address, largest_free) == 16, "P18Address::largest_free");
    require(offsetof(P18Address, total_free) == 24, "P18Address::total_free");
    require(offsetof(P18Address, working_set) == 32, "P18Address::working_set");

    require(sizeof(P18Topology) == 20, "sizeof(P18Topology)");
    require(offsetof(P18Topology, bytes) == 0, "P18Topology::bytes");
    require(offsetof(P18Topology, physical) == 4, "P18Topology::physical");
    require(offsetof(P18Topology, logical) == 8, "P18Topology::logical");
    require(offsetof(P18Topology, efficiency_classes) == 12, "P18Topology::efficiency_classes");
    require(offsetof(P18Topology, quota_lanes) == 16, "P18Topology::quota_lanes");

    require(sizeof(P18JobFacts) == 40, "sizeof(P18JobFacts)");
    require(offsetof(P18JobFacts, bytes) == 0, "P18JobFacts::bytes");
    require(offsetof(P18JobFacts, owner) == 4, "P18JobFacts::owner");
    require(offsetof(P18JobFacts, stolen) == 8, "P18JobFacts::stolen");
    require(offsetof(P18JobFacts, lockfree) == 12, "P18JobFacts::lockfree");
    require(offsetof(P18JobFacts, arena_water) == 16, "P18JobFacts::arena_water");
    require(offsetof(P18JobFacts, frame) == 24, "P18JobFacts::frame");
    require(offsetof(P18JobFacts, ray_visits) == 32, "P18JobFacts::ray_visits");
}

void verify_laa_unsigned_advance() {
    // Crosses 2 GiB (0x80000000u) up to 4 GiB LAA ceiling (0xFFFF0000u).
    const std::array<MockRegion, 4> laa_regions{{
        {0x7FFF0000ull, 0x00020000ull, true},   // straddles 0x80000000u (128 KiB)
        {0x80010000ull, 0x3FFF0000ull, false},  // reserved above 2 GiB
        {0xC0000000ull, 0x30000000ull, true},   // 768 MiB free block in upper 2 GiB
        {0xF0000000ull, 0x20000000ull, true},   // clamped at 0xFFFF0000u (0x0FFF0000 bytes)
    }};
    const FreeSummary s =
        walk_unsigned_ranges(0x7FFF0000ull, 0xFFFEFFFFull, laa_regions.data(), laa_regions.size());
    require(s.steps == 4, "LAA walk step count");
    require(s.largest_free == 0x30000000ull, "LAA largest free block above 2 GiB");
    require(s.total_free == 0x00020000ull + 0x30000000ull + 0x0FFF0000ull,
            "LAA total free sum across 0x80000000u..0xFFFF0000u");

    // Non-advancing region (next <= at) must terminate without looping.
    const std::array<MockRegion, 2> stalled{{
        {0x80000000ull, 0ull, true},
        {0x80000000ull, 0x10000ull, true},
    }};
    const FreeSummary stopped =
        walk_unsigned_ranges(0x80000000ull, 0xFFFFFFFFull, stalled.data(), stalled.size());
    require(stopped.steps == 0 && stopped.total_free == 0, "stalled region guard");
}

void verify_rss_and_live_api() {
    require(safe_rss_bytes(2, 1024, -1) == 0, "negative page_size rejected");
    require(safe_rss_bytes(2, 1024, 0) == 0, "zero page_size rejected");
    require(safe_rss_bytes(1, 1024, 4096) == 0, "short scan rejected");
    require(safe_rss_bytes(2, std::numeric_limits<unsigned long long>::max(), 4096) == 0,
            "u64 rss overflow rejected");
    require(safe_rss_bytes(2, 100, 4096) == 409600ull, "normal rss calculation");

    P18Address bad_addr{};
    bad_addr.bytes = sizeof(bad_addr) - 1;
    require(p18_jobs_address(nullptr) == 0, "null address rejected");
    require(p18_jobs_address(&bad_addr) == 0, "wrong address size rejected");

    P18Topology bad_topo{};
    bad_topo.bytes = 0;
    require(p18_jobs_topology(nullptr) == 0, "null topology rejected");
    require(p18_jobs_topology(&bad_topo) == 0, "wrong topology size rejected");

    P18Address addr{};
    addr.bytes = sizeof(addr);
    require(p18_jobs_address(&addr) == 1, "live p18_jobs_address");
    require(addr.bytes == 40 && addr.pointer_bits == sizeof(void*) * 8, "live address fields");
#ifndef _WIN32
    require(addr.executable_laa == UINT32_MAX && addr.free_known == 0,
            "Linux address unknown fields");
#endif

    P18Topology topo{};
    topo.bytes = sizeof(topo);
    require(p18_jobs_topology(&topo) == 1, "live p18_jobs_topology");
    require(topo.bytes == 20 && topo.quota_lanes >= 1 && topo.quota_lanes <= 2,
            "live topology fields");
}
}  // namespace

int main() {
    verify_abi_layout();
    verify_laa_unsigned_advance();
    verify_rss_and_live_api();
    std::printf("l169_abi_laa_test: PASS\n");
    return 0;
}
