// 【职责】采样自己进程的工作集、可用地址区间及当前程序大地址标志。
// 【上下游】供本机性能报告读取；Linux x64 不把臆定地址上限当成真实完整空闲块。
// 【不变量】不访问其他进程或受保护程序；Windows 的 LAA 始终只读当前进程的 PE 标志。
// 【修改指南】不可把普通 x64 虚拟地址空洞、工作集或页表留空当作 32 位实体机器结果。
#include <algorithm>
#include <bit>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <limits>

#include "address_api.h"
#ifdef _WIN32
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>

// The Windows process API header requires the foundational types above.
#include <psapi.h>
#else
#include <sched.h>
#include <unistd.h>
#endif
namespace {
using U = std::uint64_t;
#ifdef _WIN32
uint32_t read_executable_laa(const BYTE* exe) {
    if (!exe) {
      return UINT32_MAX;
    }
    auto* dos = reinterpret_cast<const IMAGE_DOS_HEADER*>(exe);
    constexpr LONG kMinPeOffset = static_cast<LONG>(sizeof(IMAGE_DOS_HEADER));
    constexpr LONG kMaxPeOffset = 0x100000;
    if (dos->e_magic != IMAGE_DOS_SIGNATURE || dos->e_lfanew < kMinPeOffset ||
        dos->e_lfanew > kMaxPeOffset) {
      return UINT32_MAX;
    }
    auto* nt = reinterpret_cast<const IMAGE_NT_HEADERS*>(exe + dos->e_lfanew);
    if (nt->Signature != IMAGE_NT_SIGNATURE) {
      return UINT32_MAX;
    }
    return (nt->FileHeader.Characteristics & IMAGE_FILE_LARGE_ADDRESS_AWARE) != 0 ? 1u : 0u;
}
#else
U self_rss() {
    FILE* f = std::fopen("/proc/self/statm", "r");
    if (!f) {
      return 0;
    }
    unsigned long long ignored = 0, pages = 0;
    int n = std::fscanf(f, "%llu %llu", &ignored, &pages);
    std::fclose(f);
    const long page_size = sysconf(_SC_PAGESIZE);
    if (n != 2 || page_size <= 0) {
      return 0;
    }
    const U page_bytes = static_cast<U>(page_size);
    const U page_count = static_cast<U>(pages);
    if (page_count > std::numeric_limits<U>::max() / page_bytes) {
      return 0;
    }
    return page_count * page_bytes;
}
#endif
}  // namespace
extern "C" int p18_jobs_address(P18Address* o) {
    if (!o || o->bytes != sizeof(*o)) {
      return 0;
    }
    *o = {sizeof(*o), sizeof(void*) * 8, 0, UINT32_MAX, 0, 0, 0};
#ifdef _WIN32
    PROCESS_MEMORY_COUNTERS m{};
    m.cb = sizeof(m);
    if (GetProcessMemoryInfo(GetCurrentProcess(), &m, sizeof(m))) {
      o->working_set = m.WorkingSetSize;
    }
    o->executable_laa = read_executable_laa(reinterpret_cast<const BYTE*>(GetModuleHandleW(nullptr)));
    SYSTEM_INFO info{};
    GetSystemInfo(&info);
    U at = reinterpret_cast<uintptr_t>(info.lpMinimumApplicationAddress);
    U end = U(reinterpret_cast<uintptr_t>(info.lpMaximumApplicationAddress)) + 1;
    while (at < end) {
        MEMORY_BASIC_INFORMATION x{};
        if (!VirtualQuery(reinterpret_cast<void*>(static_cast<uintptr_t>(at)), &x, sizeof(x))) {
          return 1;
        }
        U next = std::min(end, U(reinterpret_cast<uintptr_t>(x.BaseAddress)) + U(x.RegionSize));
        if (next <= at) {
          return 1;
        }
        if (x.State == MEM_FREE) {
            o->largest_free = std::max(o->largest_free, next - at);
            o->total_free += next - at;
        }
        at = next;
    }
    o->free_known = 1;
#else
    o->working_set = self_rss();
#endif
    return 1;
}
extern "C" int p18_jobs_topology(P18Topology* o) {
    if (!o || o->bytes != sizeof(*o)) {
      return 0;
    }
    *o = {sizeof(*o), 0, 0, 0, 1};
#ifdef _WIN32
    alignas(8) unsigned char data[64 * 1024];
    DWORD used = sizeof data;
    if (!GetLogicalProcessorInformationEx(
            RelationProcessorCore, reinterpret_cast<PSYSTEM_LOGICAL_PROCESSOR_INFORMATION_EX>(data),
            &used)) {
      return 1;
    }
    bool seen[256]{};
    for (DWORD i = 0; i < used;) {
        auto* x = reinterpret_cast<const SYSTEM_LOGICAL_PROCESSOR_INFORMATION_EX*>(data + i);
        if (!x->Size || x->Size > used - i) {
          return 1;
        }
        ++o->physical;
        unsigned e = x->Processor.EfficiencyClass;
        if (!seen[e]) {
            seen[e] = true;
            ++o->efficiency_classes;
        }
        for (unsigned g = 0; g < x->Processor.GroupCount; g++) {
          o->logical += std::popcount(x->Processor.GroupMask[g].Mask);
        }
        i += x->Size;
    }
    if (o->physical >= 3) {
      o->quota_lanes = 2;
    }
#else
    cpu_set_t allowed;
    CPU_ZERO(&allowed);
    if (sched_getaffinity(0, sizeof(allowed), &allowed) == 0) {
      o->logical = CPU_COUNT(&allowed);
    }
    if (o->logical >= 3) {
      o->quota_lanes = 2;
    }
#endif
    return 1;
}
