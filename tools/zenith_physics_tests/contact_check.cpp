// 【模块职责】用锥与极锥互补条件、各向同性滑行、无外力角落堆叠复核真实接触内核。
// 【上游入口与下游输出】verify.py 运行本程序；输出 JSON 原始距离、能量和随机种子统计。
// 【线程模型与不变量】单进程单线程，20 个刚体的墙角测试不含重力、睡眠或阻尼辅助。
// 【安全修改指南（供人类与轻量 AI 阅读）】改摩擦计算时保留轴向限幅负对照和跨语言可读输出。
#include "solid.hpp"
#include "zenith_bridge.h"
#include <iomanip>
#include <iostream>
#include <memory>
#include <random>
#include <stdexcept>

namespace
{
constexpr double gravity = 9.81;
constexpr double mu = .55;
constexpr double step = 1.0 / 120.0;
constexpr double speed = 6.125;

void require(bool condition)
{
    if (!condition)
    {
        throw std::runtime_error("failed physical contact invariant");
    }
}

// 导出 ABI 的一步为一个块投影；实际输入是施加累计冲量之后的局部速度 [m/s]。
double slide(double angle, bool wrong)
{
    double east = speed * std::cos(angle);
    double north = speed * std::sin(angle);
    double distance = 0;
    for (int tick = 0; tick < 240; ++tick)
    {
        const double prior = std::hypot(east, north);
        if (prior < 1.e-13)
        {
            return distance;
        }
        if (wrong)
        {
            const double loss = mu * gravity * step;
            east -= std::clamp(east, -loss, loss);
            north -= std::clamp(north, -loss, loss);
        }
        else
        {
            double impulse[3]{};
            for (int pass = 0; pass < 28; ++pass)
            {
                const double relative[]{impulse[0] - gravity * step, east + impulse[1], north + impulse[2]};
                require(kpu_contact_step(relative, 1, mu, impulse) == 1);
            }
            east += impulse[1];
            north += impulse[2];
        }
        distance += .5 * (prior + std::hypot(east, north)) * step;
    }
    throw std::runtime_error("did not stop");
}

double frameSlide(double angle)
{
    const V normal{0, 1, 0};
    const auto frame = body::ContactFrame::from(normal);
    V velocity{float(speed * std::cos(angle)), 0, float(speed * std::sin(angle))};
    double distance = 0;
    for (int tick = 0; tick < 240; ++tick)
    {
        const double prior = std::hypot(velocity.x, velocity.z);
        if (prior < 1.e-8)
        {
            return distance;
        }
        velocity.y -= gravity * step;
        V shear{};
        float compression = 0;
        for (int pass = 0; pass < 8; ++pass)
        {
            velocity += frame.update(normal, velocity, 1, compression, shear);
        }
        distance += .5 * (prior + std::hypot(velocity.x, velocity.z)) * step;
    }
    throw std::runtime_error("native frame did not stop");
}

template <class Solver> double directions(const char *key, Solver solve)
{
    std::array<double, 360> samples{};
    double sum = 0;
    std::cout << '"' << key << "_distances_m\":[";
    for (int degree = 0; degree < 360; ++degree)
    {
        const double angle = degree * (std::numbers::pi / 180.0);
        const auto distance = solve(angle);
        samples[degree] = distance;
        sum += distance;
        std::cout << (degree ? "," : "") << distance;
    }
    const double mean = sum / samples.size();
    double peak = 0;
    for (const auto distance : samples)
    {
        peak = std::max(peak, std::abs(distance - mean) / mean);
    }
    std::cout << "],\"" << key << "_relative_error\":" << peak << ",";
    require(std::isfinite(peak) && mean > 0);
    return peak;
}

// Moreau 分解的独立判定：投影在锥内，残差在极锥内，二者正交。尺度统一到 N·s。
double checkSeed(unsigned int seed, int *counts)
{
    std::mt19937_64 random(seed);
    std::uniform_real_distribution<double> draw(-1, 1);
    const double scale = std::pow(10., 7 * draw(random));
    const double friction = std::pow(10., 2 * draw(random));
    const double relaxation = std::pow(10., 2 * draw(random));
    const double speedLocal[]{scale * draw(random), scale * draw(random), scale * draw(random)};
    double impulse[]{scale * draw(random), scale * draw(random), scale * draw(random)};
    const double correction = speedLocal[0] + friction * std::hypot(speedLocal[1], speedLocal[2]);
    const double height = impulse[0] - relaxation * correction;
    const double east = impulse[1] - relaxation * speedLocal[1];
    const double north = impulse[2] - relaxation * speedLocal[2];
    const double input = std::hypot(height, east, north);
    const double tangent = std::hypot(east, north);
    if (tangent <= friction * height)
    {
        ++counts[0];
    }
    else if (friction * tangent <= -height)
    {
        ++counts[1];
    }
    else
    {
        ++counts[2];
    }
    require(kpu_contact_step(speedLocal, relaxation, friction, impulse) == 1);
    const double remainder[]{height - impulse[0], east - impulse[1], north - impulse[2]};
    const double cone = std::hypot(impulse[1], impulse[2]) - friction * impulse[0];
    const double polar = remainder[0] + friction * std::hypot(remainder[1], remainder[2]);
    const double normality = std::inner_product(impulse, impulse + 3, remainder, 0.0);
    const double error = std::max({0.0, cone, polar, std::abs(normality) / input}) / input;
    require(std::isfinite(error) && error < 1.e-12);
    return error;
}

void checkInvalid()
{
    const double invalid[]{std::numeric_limits<double>::quiet_NaN(), 0, 0};
    const double valid[]{-3, 4, 0};
    double impulse[]{1, 2, 3};
    require(!kpu_contact_step(invalid, 1, mu, impulse));
    require(!kpu_contact_step(valid, -1, mu, impulse));
    require(!kpu_contact_step(valid, 1, 0, impulse));
    require(!kpu_contact_step(valid, 1, std::numeric_limits<double>::infinity(), impulse));
    require(!kpu_contact_step(nullptr, 1, mu, impulse));
    require(!kpu_contact_step(valid, 1, mu, nullptr));
    require(impulse[0] == 1 && impulse[1] == 2 && impulse[2] == 3);
}

void addWalls(ultra::Solid &world, int body)
{
    ultra::Solid::Hull hull;
    world.shape(body, hull);
    world.floor(body);
    for (int axis : {0, 2})
    {
        for (int point = 0; point < hull.count; ++point)
        {
            const V corner = hull.xyz[point];
            const float depth = -corner.axis(axis);
            if (depth > 0)
            {
                world.add(body, -1, corner, along(axis), depth, 16 + axis * 8 + point);
            }
        }
    }
}

double kinetic(const ultra::Solid &world)
{
    double total = 0;
    for (int i = 0; i < world.active; ++i)
    {
        total += world.energy(i, world.v[i], world.w[i]);
    }
    return total;
}

void cornerTick(ultra::Solid &world)
{
    world.count = 0;
    const auto prior = world.p;
    ultra::Solid::Rotations previous;
    std::copy_n(world.orientation, world.active, previous.begin());
    for (int i = 0; i < world.active; ++i)
    {
        world.quiet[i] = 0;
        world.sleep[i] = false;
        world.leader[i] = i;
        world.p.set(i, world.p[i] + world.v[i] * ultra::dt);
        const auto rate = ultra::Solid::precise(world.w[i]);
        world.orientation[i] = zenith::physics::advanceIsotropic(previous[i], rate, ultra::dt);
        world.q[i] = ultra::Q::render(world.orientation[i]);
        addWalls(world, i);
        for (int j = 0; j < i; ++j)
        {
            world.collide(i, j, prior, previous);
        }
    }
    world.solve();
}

void corner()
{
    ultra::Random random{89};
    auto objects = std::make_unique<ultra::Solid>(random);
    auto &world = *objects;
    world.active = 20;
    for (int i = 0; i < world.active; ++i)
    {
        world.p.set(i, {.065f + .137f * (i % 2), -.324f + .137f * (i / 4), .065f + .137f * (i / 2 % 2)});
        world.v.set(i, {-.5f - .2f * random.next(), -.8f - .35f * random.next(), -.3f});
        world.w.set(i, {random.both(), random.both(), random.both()});
    }
    double previous = kinetic(world);
    const double initial = previous;
    double maxGain = -std::numeric_limits<double>::infinity();
    int withContacts = 0;
    std::cout << "\"corner_energy_J\":[" << initial;
    for (int tick = 0; tick < 5000; ++tick)
    {
        cornerTick(world);
        const double current = kinetic(world);
        require(std::isfinite(current));
        withContacts += world.count > 0;
        maxGain = std::max(maxGain, current - previous);
        std::cout << "," << current;
        previous = current;
    }
    std::cout << "],\"corner_max_gain_J\":" << maxGain << ",\"corner_contact_steps\":" << withContacts;
    std::cout << ",\"corner_contact_count\":" << world.hits << ",\"corner_warm\":" << world.applied;
    std::cout << ",\"corner_unresolved\":" << world.unstable;
    require(previous < initial && maxGain <= 0 && world.hits > 100 && world.applied > 0);
}
} // namespace

int main()
{
    std::cout << std::setprecision(17) << "{";
    const double exact = directions("bridge", [](double angle) {
        return slide(angle, false);
    });
    const double wrong = directions("box_limit", [](double angle) {
        return slide(angle, true);
    });
    const double native = directions("room_float", frameSlide);
    require(exact < 1.e-12 && wrong > .08 && native < 1.e-4);
    double peak = 0;
    int counts[3]{};
    for (unsigned int seed = 1; seed <= 10000; ++seed)
    {
        peak = std::max(peak, checkSeed(seed, counts));
    }
    require(counts[0] > 0 && counts[1] > 0 && counts[2] > 0);
    checkInvalid();
    std::cout << "\"seeds\":10000,\"worst_relative_kkt\":" << peak << ",";
    std::cout << "\"stick\":" << counts[0] << ",\"apart\":" << counts[1] << ",\"slip\":" << counts[2] << ",";
    corner();
    std::cout << "}\n";
}
