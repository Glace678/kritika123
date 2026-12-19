// 【模块职责】调用真实原生衣物 ABI 并为基线与候选记录逐帧状态和时间。
// 【上游入口与下游输出】输入 481 个获准自有姿态，输出五个帧率的只读诊断记录。
// 【线程模型与不变量】单进程单角色；开始计时后不在采样路径写盘、不忽略旧帧。
// 【安全修改指南（供人类与轻量 AI 阅读）】不伪造时钟和最小值；严禁混用两个动态库。
#include "zenith_bridge.h"
#include <algorithm>
#include <array>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <vector>
#ifdef _WIN32
#include <fcntl.h>
#include <io.h>
#endif


namespace
{
using Clock = std::chrono::steady_clock;
constexpr std::array<unsigned, 5> rates{30, 60, 120, 144, 240};
std::array<KpuFabricPose, 481> poses;

struct Sample
{
    std::uint64_t frame;
    std::uint64_t count;
    std::array<std::uint64_t, 4> outside;
    KpuFabricFrame state{};
};

std::uint64_t elapsed(Clock::time_point first, Clock::time_point last)
{
    return std::chrono::duration_cast<std::chrono::nanoseconds>(last - first).count();
}

bool sample(KpuFabric *model, unsigned frame, unsigned rate, Sample &row, int &current)
{
    const auto start = Clock::now();
    const int due = kpu_fabric_due(model, frame, rate);
    const auto posed = Clock::now();
    if (due < 1 || due > 8 || current + due > 480)
    {
        return false;
    }
    const int advanced = kpu_fabric_advance(model, poses.data() + current + 1, due);
    const auto stepped = Clock::now();
    const int read = kpu_fabric_read(model, &row.state, sizeof(row.state));
    const auto stop = Clock::now();
    current += due;
    row.frame = frame;
    row.count = due;
    row.outside = {elapsed(start, posed), elapsed(posed, stepped), elapsed(stepped, stop), elapsed(start, stop)};
    return advanced == 1 && read == 1 && row.state.tick == std::uint64_t(current);
}

bool run(unsigned rate)
{
    std::vector<Sample> rows(rate * 2);
    const auto start = Clock::now();
    auto *model = kpu_fabric_create(poses.data());
    const auto initialized = Clock::now();
    if (!model)
    {
        return false;
    }
    int current = 0;
    for (unsigned frame = 1; frame <= rows.size(); ++frame)
    {
        if (!sample(model, frame, rate, rows[frame - 1], current))
        {
            kpu_fabric_release(model);
            return false;
        }
    }
    kpu_fabric_release(model);
    const std::uint64_t stamp[]{rate, rows.size(), elapsed(start, initialized)};
    return current == 480 && std::fwrite(stamp, sizeof(stamp), 1, stdout) == 1
        && std::fwrite(rows.data(), sizeof(Sample), rows.size(), stdout) == rows.size();
}
}

int main()
{
#ifdef _WIN32
    if (_setmode(_fileno(stdin), _O_BINARY) < 0 || _setmode(_fileno(stdout), _O_BINARY) < 0)
    {
        return 5;
    }
#endif
    static_assert(sizeof(Sample) == sizeof(KpuFabricFrame) + 6 * sizeof(std::uint64_t));
    if (std::fread(poses.data(), sizeof(KpuFabricPose), poses.size(), stdin) != poses.size()
        || std::fgetc(stdin) != EOF || std::ferror(stdin))
    {
        return 1;
    }
    const std::uint64_t header[]{sizeof(KpuFabricFrame), rates.size()};
    if (std::fwrite(header, sizeof(header), 1, stdout) != 1)
    {
        return 2;
    }
    if (!std::all_of(rates.begin(), rates.end(), run))
    {
        return 3;
    }
    return std::fflush(stdout) == 0 ? 0 : 4;
}
