// 【模块职责】经导出 C 桥执行正式练习房间回放，核验完整历史重算、无效输入原子性和宿主浮点现场。
// 【上游入口与下游输出】读取与 Java 相同的双人动作流，输出一千帧和两万次重算的原始小端状态。
// 【线程模型与不变量】每次只跑一个指定后端；读回所有 32 个槽，不以内核内部计数替代字节对账。
// 【安全修改指南（供人类与轻量 AI 阅读）】由 arena_check.py 提供独立输出目录，失败打印定位种子。
#include "zenith_bridge.h"
#include <array>
#include <chrono>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <memory>
#include <stdexcept>
#include <unistd.h>
#if defined(__SSE2__)
#include <xmmintrin.h>
#endif

namespace
{
constexpr int key = 35;
constexpr int last = key + 9;
using Bytes = std::array<uint8_t, 304>;
using Room = std::unique_ptr<KpuDuel, decltype(&kpu_duel_release)>;
using Clock = std::chrono::steady_clock;

void require(bool value, const char *label)
{
    if (!value)
    {
        throw std::runtime_error(label);
    }
}

class Replay
{
    std::ifstream input;
    std::ofstream out;
    std::ofstream timer;
    uint64_t first;
    uint64_t second;
    unsigned mode;
    unsigned seed = 0;

    template <typename Value>
    Value read()
    {
        Value result = 0;
        for (unsigned i = 0; i < sizeof(Value); ++i)
        {
            const int byte = input.get();
            require(byte >= 0, "short input");
            result |= static_cast<Value>(byte) << (i * 8);
        }
        return result;
    }

    Room create() const
    {
        Room room(kpu_duel_create(first, second, mode), kpu_duel_release);
        require(room != nullptr, "cannot create room");
        return room;
    }

    static Bytes frame(const Room &room, int tick)
    {
        Bytes state{};
        const auto size = kpu_duel_history(room.get(), tick, state.data(), state.size());
        require(size == state.size(), "bad state size");
        return state;
    }

    void emit(const Bytes &bytes)
    {
        out.write(reinterpret_cast<const char *>(bytes.data()), bytes.size());
        require(out.good(), "output failed");
    }

    void boundaries()
    {
        require(!kpu_duel_create(0, second, mode), "zero uid");
        require(!kpu_duel_create(first, first, mode), "duplicate seat");
        require(!kpu_duel_create(first, UINT64_MAX, mode), "invalid uid");
        require(!kpu_duel_create(first, second, 17), "invalid mode");
        require(!kpu_duel_step(nullptr, 0, 0), "null room");
        require(!kpu_duel_correct(nullptr, 1, first, 0), "null correction");
        auto room = create();
        require(!kpu_duel_history(room.get(), 0, nullptr, 304), "null buffer");
        require(!kpu_duel_correct(room.get(), 0, first, 0), "initial input");
#if defined(__SSE2__)
        const unsigned original = _mm_getcsr();
        const unsigned altered = (original | 0x8040u | 0x4000u) & ~0x2000u;
        _mm_setcsr(altered);
        const bool ok = kpu_duel_step(room.get(), 5, 2);
        const bool preserved = _mm_getcsr() == altered;
        _mm_setcsr(original);
        auto reference = create();
        require(ok && preserved && kpu_duel_step(reference.get(), 5, 2), "host control word");
        require(frame(room, 1) == frame(reference, 1), "rounding drift");
#endif
    }

    void normal()
    {
        auto room = create();
        timer << getpid();
        for (int tick = 1; tick <= 1000; ++tick)
        {
            const auto a = read<uint32_t>();
            const auto b = read<uint32_t>();
            const auto start = Clock::now();
            const int ok = kpu_duel_step(room.get(), a, b);
            const auto elapsed = std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now() - start);
            require(ok && elapsed.count() > 0, "step measurement");
            timer << ' ' << elapsed.count();
            emit(frame(room, tick));
        }
        timer << '\n';
        require(timer.good(), "timings failed");
    }

    void rejectInvalid(const Room &late, uint64_t uid)
    {
        auto *room = late.get();
        const auto before = frame(late, last);
        Bytes scratch{};
        require(!kpu_duel_correct(room, key - 1, uid, 0), "expired correction");
        require(!kpu_duel_correct(room, key, INT64_MAX, 0), "foreign seat");
        require(!kpu_duel_correct(room, key, uid, UINT32_MAX), "invalid word");
        require(!kpu_duel_correct(room, last + 1, uid, 0), "future correction");
        require(!kpu_duel_step(room, 3, 0), "invalid axis");
        require(!kpu_duel_step(room, 0, 2001u << 8), "invalid RTT");
        require(!kpu_duel_history(room, last - 32, scratch.data(), 304), "expired slot");
        require(!kpu_duel_history(room, last, scratch.data(), 303), "short buffer");
        require(before == frame(late, last), "rejection mutated state");
    }

    void property()
    {
        seed = read<uint32_t>();
        const bool right = seed & 1;
        const uint64_t uid = right ? second : first;
        auto reference = create();
        auto late = create();
        uint32_t revision = 0;
        for (int t = 1; t <= last; ++t)
        {
            auto a = read<uint32_t>();
            auto b = read<uint32_t>();
            require(kpu_duel_step(reference.get(), a, b), "reference advance");
            if (t == key)
            {
                auto &missing = right ? b : a;
                revision = missing;
                missing = 0;
            }
            require(kpu_duel_step(late.get(), a, b), "predicted advance");
        }
        require(frame(reference, last) != frame(late, last), "unobserved negative control");
        rejectInvalid(late, uid);
        for (int pass = 0; pass < 2; ++pass)
        {
            require(kpu_duel_correct(late.get(), key, uid, revision), "correction failed");
            for (int t = last - 31; t <= last; ++t)
            {
                require(frame(reference, t) == frame(late, t), "history divergence");
            }
        }
        emit(frame(late, last));
    }

public:
    explicit Replay(char **args)
        : input(args[1], std::ios::binary), out(args[2], std::ios::binary), timer(args[3]),
          first(read<uint64_t>()), second(read<uint64_t>()), mode(static_cast<unsigned>(std::stoul(args[4])))
    {
        require(mode < 3 && (kpu_duel_backends() & (1u << mode)), "backend unavailable");
    }

    void run()
    {
        try
        {
            normal();
            boundaries();
            for (int index = 0; index < 20000; ++index)
            {
                property();
            }
            require(input.peek() < 0, "trailing bytes");
        }
        catch (const std::exception &error)
        {
            std::cerr << "seed " << seed << ": " << error.what() << '\n';
            throw;
        }
    }
};
} // namespace

int main(int argc, char **argv)
{
    require(argc == 5, "provide stream, states, timings and mode");
    Replay(argv).run();
}
