// 【模块职责】在练习室成功推进或修正后原子发布 600 帧滚动记录，首次终局另存不超过 300 帧的片段。
// 【上游入口与下游输出】时间轴唯一写者调用 publish；任意本地读者通过 copy 获取一致版本的 DLR1。
// 【线程模型与不变量】32 位无锁原子字；读者单次尝试，冲突即返回 0。释放前必须等待读者退出。
// 【安全修改指南（供人类与轻量 AI 阅读）】不能只存最近一个状态：重放起点需要九帧历史。修正必须撤回旧终局。
#pragma once
#include "duel_packet.hpp"
#include <atomic>
#if defined(_WIN32)
#ifndef NOMINMAX
#define NOMINMAX
#endif
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#include <windows.h>
#else
#include <chrono>
#endif

namespace zenith::duel::clip
{
struct Monotonic
{
#if defined(_WIN32)
    std::uint64_t frequency{};
    std::uint64_t origin{};
    std::uint64_t previous{};

    bool start()
    {
        LARGE_INTEGER speed{};
        LARGE_INTEGER reading{};
        if (!QueryPerformanceFrequency(&speed) || !QueryPerformanceCounter(&reading))
        {
            return false;
        }
        if (speed.QuadPart <= 0 || speed.QuadPart > 10000000000LL || reading.QuadPart < 0)
        {
            return false;
        }
        frequency = std::uint64_t(speed.QuadPart);
        origin = std::uint64_t(reading.QuadPart);
        return true;
    }

    bool sample(std::uint64_t &elapsed)
    {
        LARGE_INTEGER stamp{};
        if (!QueryPerformanceCounter(&stamp) || stamp.QuadPart < 0 || std::uint64_t(stamp.QuadPart) < origin)
        {
            return false;
        }
        // 先求开局以来的整纳秒，再取差值。舍入不随帧数累计，且不引入设置系统时间的运行库函数。
        const std::uint64_t ticks = std::uint64_t(stamp.QuadPart) - origin;
        const std::uint64_t seconds = ticks / frequency;
        if (seconds > 10000000000ULL)
        {
            return false;
        }
        const std::uint64_t now = seconds * 1000000000 + ((ticks % frequency) * 1000000000) / frequency;
        if (now < previous)
        {
            return false;
        }
        elapsed = now - previous;
        previous = now;
        return true;
    }
#else
    using Clock = std::chrono::steady_clock;
    Clock::time_point previous{};

    bool start()
    {
        previous = Clock::now();
        return true;
    }

    bool sample(std::uint64_t &elapsed)
    {
        const auto now = Clock::now();
        if (now < previous)
        {
            return false;
        }
        elapsed = std::uint64_t(std::chrono::duration_cast<std::chrono::nanoseconds>(now - previous).count());
        previous = now;
        return true;
    }
#endif
};
} // namespace zenith::duel::clip

namespace zenith::duel::clip
{
using Atomic = std::atomic<Word32>;
static_assert(Atomic::is_always_lock_free);
constexpr auto relaxed = std::memory_order_relaxed;
constexpr unsigned frames = 640;
constexpr unsigned groups = 24;
static_assert(frames >= maximum + stride && groups * stride >= frames + prefix);

template <unsigned size> struct Slot
{
    static_assert(size % 4 == 0);
    std::array<Atomic, size / 4> fields{};

    void write(const Byte *source, unsigned bytes = size)
    {
        for (unsigned i = 0; i < bytes / 4; ++i)
        {
            fields[i].store(load(source + i * 4), relaxed);
        }
    }

    void read(Byte *destination, unsigned bytes = size) const
    {
        for (unsigned i = 0; i < bytes / 4; ++i)
        {
            store(destination + i * 4, fields[i].load(relaxed));
        }
    }
};

struct Storage
{
    std::array<Slot<frameBytes>, groups * prefix> states{};
    std::array<Slot<record>, frames> steps{};
    Slot<capacity(finish)> ending{};
    Atomic endingBytes{};
    Atomic now{};

    static unsigned checkpoint(unsigned tick)
    {
        return tick / stride % groups * prefix + tick % stride;
    }

    void append(const Frame &frame, std::uint64_t elapsed, bool revised)
    {
        const auto tick = unsigned(frame.tick);
        State state;
        Snapshot{state.data()}.write(frame);
        if (tick % stride < prefix)
        {
            states[checkpoint(tick)].write(state.data());
        }
        if (!tick)
        {
            return;
        }
        auto &entry = steps[tick % frames];
        std::array<Byte, record> buffer{};
        if (revised)
        {
            entry.read(buffer.data());
        }
        else
        {
            store(buffer.data() + 12, Word32(elapsed));
            store(buffer.data() + 16, Word32(elapsed >> 32));
        }
        store(buffer.data(), frame.left.state[Word]);
        store(buffer.data() + 4, frame.right.state[Word]);
        store(buffer.data() + 8, crc(state.data(), frameBytes));
        entry.write(buffer.data());
    }

    unsigned pack(unsigned last, unsigned count, Byte *destination, Layout &plan) const
    {
        if (!plan.set(last, count))
        {
            return 0;
        }
        Byte *cursor = destination + header;
        for (unsigned i = 0; i < plan.history; ++i)
        {
            states[checkpoint(plan.base + i)].read(cursor);
            cursor += frameBytes;
        }
        for (unsigned tick = plan.base + plan.history; tick <= last; ++tick)
        {
            steps[tick % frames].read(cursor);
            cursor += record;
        }
        return plan.bytes;
    }

    void end(unsigned tick)
    {
        std::array<Byte, capacity(finish)> buffer;
        Layout plan;
        const unsigned length = pack(tick, std::min(tick, finish), buffer.data(), plan);
        plan.seal(buffer.data());
        ending.write(buffer.data(), length);
        endingBytes.store(length, relaxed);
    }

    unsigned take(unsigned count, Byte *data, Layout &plan) const
    {
        if (count)
        {
            return pack(now.load(relaxed), count, data, plan);
        }
        const unsigned length = endingBytes.load(relaxed);
        ending.read(data, length);
        return length;
    }
};
} // namespace zenith::duel::clip

namespace zenith::duel
{
class FlightRecorder
{
    clip::Storage tape{};
    clip::Atomic sequence{};
    unsigned decided = 0;
    clip::Monotonic clock;

public:
    bool bind(Arena &arena)
    {
        if (arena.current || !clock.start())
        {
            return false;
        }
        tape.append(arena.slot(0), 0, false);
        return true;
    }

    void publish(Arena &arena, unsigned correction)
    {
        const auto revision = sequence.load(clip::relaxed);
        if (revision >= UINT32_MAX - 1)
        {
            // 即使宿主对同一时刻进行异常多次修订，也不复用版本号或影响物理时间轴。
            sequence.store(UINT32_MAX, std::memory_order_release);
            return;
        }
        const auto current = unsigned(arena.current);
        const auto first = correction ? correction : current;
        std::uint64_t elapsed = 0;
        if (!correction && !clock.sample(elapsed))
        {
            sequence.store(UINT32_MAX, std::memory_order_release);
            return;
        }
        sequence.store(revision + 1, clip::relaxed);
        std::atomic_thread_fence(std::memory_order_release);
        if (decided >= first)
        {
            decided = 0;
            tape.endingBytes.store(0, clip::relaxed);
        }
        for (unsigned tick = first; tick <= current; ++tick)
        {
            const auto &state = arena.slot(tick);
            tape.append(state, elapsed, correction != 0);
            if (!decided && (!state.left.state[Hp] || !state.right.state[Hp]))
            {
                decided = tick;
                tape.end(tick);
            }
        }
        tape.now.store(current, clip::relaxed);
        sequence.store(revision + 2, std::memory_order_release);
    }

    unsigned copy(unsigned count, clip::Byte *dst, unsigned bytes) const
    {
        const auto version = sequence.load(std::memory_order_acquire);
        if ((version & 1) || !dst || count > clip::maximum)
        {
            return 0;
        }
        // 先写私有缓冲。任一字读到后继写入都会经成对的 release/acquire 栅栏使末尾版本检查失败。
        std::array<clip::Byte, clip::capacity(clip::maximum)> temp;
        clip::Layout plan;
        const unsigned size = tape.take(count, temp.data(), plan);
        std::atomic_thread_fence(std::memory_order_acquire);
        if (!size || size > bytes || version != sequence.load(clip::relaxed))
        {
            return 0;
        }
        if (count)
        {
            // 校验只依赖已复制的私有字节，放在版本检查之后，避免放大并发读冲突窗口。
            plan.seal(temp.data());
        }
        std::memcpy(dst, temp.data(), size);
        return size;
    }
};
static_assert(sizeof(FlightRecorder) <= 128 * 1024);
} // namespace zenith::duel
