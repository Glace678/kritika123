// 【模块职责】通过正式房间的刚体积分、扫掠网格和碰撞列表验证两运动方块对穿反例。
// 【上游入口与下游输出】sweep_check.py 单独编译并链接生产库，输出真实碰撞分支命中数和误差。
// 【线程模型与不变量】每轮重置两个方块及触点热启动；不改变原房间的速度上限或固定时间步。
// 【安全修改指南（供人类与轻量 AI 阅读）】高速桥的三百米每秒结论与本场景每侧二十五米每秒分列，不能互相代替。
#include "solid.hpp"
#include <memory>

namespace
{
using namespace ultra;
using zenith::physics::Rotation;

struct Trial
{
    Random rng{6326};
    std::unique_ptr<Water> water = std::make_unique<Water>(rng);
    std::unique_ptr<Solid> solid = std::make_unique<Solid>(rng);
    int discreteMisses = 0;
    int continuous = 0;
    int unresolved = 0;
    double maxError = 0;

    void run(unsigned seed)
    {
        auto &scene = *solid;
        rng.state = seed;
        const float angle = 2 * pi * rng.next();
        const V axis{std::cos(angle), 0, std::sin(angle)};
        const Rotation facing{std::cos(-angle / 2.), {0, std::sin(-angle / 2.), 0}};
        const float halfSpan = .094f + rng.next() * .034f;
        const V center{1 + 10 * rng.next(), 2.f, 1 + 10 * rng.next()};
        scene.active = 2;
        for (int i = 0; i < scene.active; ++i)
        {
            const float sign = i == 0 ? 1.f : -1.f;
            scene.p.set(i, center + axis * (sign * halfSpan));
            scene.v.set(i, widen(axis * (-sign * 25.f)));
            scene.w.set(i, {});
            scene.orientation[i] = facing;
            scene.q[i] = Q::render(facing);
            scene.sleep[i] = false;
            scene.quiet[i] = 0;
        }
        scene.cache[Solid::slot(1, 0, 65)] = {};
        const V crossed = scene.p[0] - scene.p[1] + renderValue((scene.v[0] - scene.v[1]) * dt);
        discreteMisses += dot(crossed, axis) < -2 * Solid::half;
        const auto before = scene.unstable;
        scene.step(*water, rng, 1);
        unresolved += scene.unstable != before;
        continuous += scene.count == 1 && scene.list[0].key == 65;
        const auto separation = dot(scene.p[0] - scene.p[1], axis);
        const double error = std::abs(separation - (2 * Solid::half + 1.e-6));
        if (!std::isfinite(error))
        {
            throw "nonfinite gap";
        }
        maxError = std::max(maxError, error);
    }
};
} // namespace

int main()
{
    Trial trial;
    for (unsigned seed = 1; seed <= 10000; ++seed)
    {
        trial.run(seed);
    }
    std::printf("{\"cases\":10000,\"continuous\":%d,\"discrete_misses\":%d,",
                trial.continuous, trial.discreteMisses);
    std::printf("\"max_error\":%.17g,\"unresolved\":%d}\n", trial.maxError, trial.unresolved);
    const bool passed = trial.continuous == 10000 && trial.discreteMisses == 10000;
    return !(passed && trial.unresolved == 0 && trial.maxError < 3.e-6);
}
