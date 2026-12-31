// 【模块职责】用锥与极锥互补条件、各向同性滑行、无外力角落堆叠复核真实接触内核。
// 【上游入口与下游输出】verify.py 运行本程序；输出 JSON 原始距离、能量和随机种子统计。
// 【线程模型与不变量】单进程单线程，20 个刚体的墙角测试不含重力、睡眠或阻尼辅助。
// 【安全修改指南（供人类与轻量 AI 阅读）】改摩擦计算时保留轴向限幅负对照和跨语言可读输出。
#include "solid.hpp"
#include "rigid.hpp"
#include "contact_frame.hpp"
#include <cstring>
#include <type_traits>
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

// 走真实平动房间的接触列表、热缓存、重试和六遍投影。只让一个 1 kg 物体着地。
// 该测试不把 32 位显示快照作为积分器输入，也不依赖图形帧的刷新率。
double translationSlide(body::Rigid &room, double angle)
{
    const V up{0, 1, 0};
    const auto slot = body::Rigid::slot(0, -1);
    room.cache[slot] = {};
    room.v.set(0, {speed * std::cos(angle), 0, speed * std::sin(angle)});
    room.p.set(0, {});
    double distance = 0;
    const auto priorHits = room.collisions;
    for (int tick = 0; tick < 240; ++tick)
    {
        const auto entry = room.v[0];
        const double prior = std::hypot(entry.x, entry.z);
        if (prior < 1.e-13)
        {
            require(room.collisions == priorHits + tick);
            return distance;
        }
        room.contacts.clear();
        room.v.set(0, {entry.x, entry.y - gravity * step, entry.z});
        room.add(0, -1, up, 0);
        if (tick > 0)
        {
            require(room.contacts.front().impulse > 0);
        }
        const double start = room.energy();
        room.solve();
        const auto next = room.v[0];
        require(room.energy() <= start);
        distance += .5 * (prior + std::hypot(next.x, next.z)) * step;
    }
    throw std::runtime_error("translation did not stop");
}

template <class T> bool sameBits(T a, T b)
{
    static_assert(std::is_trivially_copyable_v<T>);
    static_assert(sizeof(ultra::Motion) == 3 * sizeof(double) && sizeof(V) == 3 * sizeof(float));
    return std::memcmp(&a, &b, sizeof(T)) == 0;
}

// 同一个初始条件，逐帧对照双精度速度、单精度位置和累计冲量，防止预览截断掩盖差异。
void equalRates(const body::Rigid &first, const body::Rigid &other)
{
    require(first.collisions == other.collisions);
    require(first.contacts.size() == other.contacts.size());
    for (int i = 0; i < body::B; ++i)
    {
        require(sameBits(first.v[i], other.v[i]));
        require(sameBits(first.p.get(i), other.p.get(i)));
    }
    for (size_t j = 0; j < first.contacts.size(); ++j)
    {
        const auto &a = first.contacts[j];
        const auto &b = other.contacts[j];
        require(a.a == b.a && a.b == b.b && sameBits(a.impulse, b.impulse));
        require(sameBits(a.friction, b.friction) && sameBits(a.n, b.n));
    }
}

int compareRates()
{
    auto pure = std::make_unique<body::Rigid>(true);
    auto native = std::make_unique<body::Rigid>(false);
    std::unique_ptr<body::Rigid> packed;
#ifdef KP_INTEL
    if (native->lane == 16 && __builtin_cpu_supports("avx2"))
    {
        packed = std::make_unique<body::Rigid>(true);
        packed->lane = 8;
    }
#endif
    for (uint32_t tick = 0; tick < 240; ++tick)
    {
        pure->tick(tick);
        native->tick(tick);
        equalRates(*pure, *native);
        if (packed)
        {
            packed->tick(tick);
            equalRates(*pure, *packed);
        }
    }
    require(pure->collisions > 0);
    return native->lane;
}

// 已退役的单精度投影独立保留，仍逐项报告它不符合精度门槛。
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

// 在真实单体接触岛加重力与地面约束，逐步走热缓存、分裂位置和能量回滚。
// 质心处的单位质量滑块无附加力矩，以速度梯形积分测距，不量化渲染坐标。
double solveSlide(double angle, V outward)
{
    ultra::Random random{79};
    auto state = std::make_unique<ultra::Solid>(random);
    auto &world = *state;
    world.active = 1;
    const auto frame = ultra::SurfaceFrame::from(outward);
    const auto tangent = frame.across * std::cos(angle) + frame.alongPlane * std::sin(angle);
    world.v.set(0, tangent * speed);
    world.w.set(0, {});
    world.p.set(0, {});
    world.leader[0] = 0;
    require(world.massInv[0] == 1);
    double distance = 0;
    for (int tick = 0; tick < 240; ++tick)
    {
        const double prior = frame.tangent(world.v[0]).norm();
        if (prior < 1.e-13)
        {
            require(world.applied + 1 == world.hits && world.hits == uint64_t(tick));
            require(!world.sleep[0] && world.w[0].norm() == 0);
            return distance;
        }
        world.v.set(0, world.v[0] - frame.normal * (gravity * step));
        world.count = 0;
        world.add(0, -1, world.p[0], outward, 0, 0);
        const double start = world.energy(0, world.v[0], world.w[0]);
        world.solve();
        require(world.energy(0, world.v[0], world.w[0]) <= start);
        distance += .5 * (prior + frame.tangent(world.v[0]).norm()) * step;
    }
    throw std::runtime_error("sliding contact island did not stop");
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

struct BoundaryProbe
{
    const char *name;
    double impulse[3];
    bool viaBridge;
};

void evaluateBoundary(const double (&in)[3], const double (&out)[3], double &ratio, double &error)
{
    const double input = std::hypot(in[0], in[1], in[2]);
    if (input == 0.0)
    {
        error = std::hypot(out[0], out[1], out[2]);
        ratio = (error == 0.0) ? 0.0 : std::numeric_limits<double>::quiet_NaN();
        return;
    }
    const double u[3]{out[0] / input, out[1] / input, out[2] / input};
    const double r[3]{(in[0] - out[0]) / input, (in[1] - out[1]) / input, (in[2] - out[2]) / input};
    const double tangent = std::hypot(u[1], u[2]);
    const double normality = u[0] * r[0] + u[1] * r[1] + u[2] * r[2];
    error = std::max({0.0, tangent - u[0], r[0] + std::hypot(r[1], r[2]), std::abs(normality)});
    if (u[0] > 0.0)
    {
        ratio = tangent / u[0];
    }
    else if (tangent == 0.0)
    {
        ratio = 0.0;
    }
}

void writeJsonNumber(double value)
{
    if (std::isfinite(value))
    {
        std::cout << value;
    }
    else
    {
        std::cout << "null";
    }
}

void checkBoundaryScales(bool strictSubnormal)
{
    constexpr BoundaryProbe probes[]{
        {"small_normal_cone", {1.e-200, 1.e-180, 0.0}, true},
        {"small_normal_polar", {-1.e-200, 2.e-200, 0.0}, true},
        {"subnormal_impulse", {1.e-315, 2.e-315, 0.0}, true},
        {"large_scale_1e150", {1.e150, 2.e150, 0.0}, false},
        {"large_scale_1e200", {1.e200, 2.e200, 0.0}, false},
        {"signed_zero_all", {-0.0, -0.0, -0.0}, true},
        {"signed_zero_tangent", {1.0, -0.0, -0.0}, true},
    };
    const double zeroVel[3]{0.0, 0.0, 0.0};
    std::cout << "\"boundary_probes\":[";
    for (size_t i = 0; i < std::size(probes); ++i)
    {
        const auto &probe = probes[i];
        double out[3]{probe.impulse[0], probe.impulse[1], probe.impulse[2]};
        if (probe.viaBridge)
        {
            require(kpu_contact_step(zeroVel, 1.0, 1.0, out) == 1);
            require(std::isfinite(out[0]) && std::isfinite(out[1]) && std::isfinite(out[2]));
        }
        else
        {
            require(kpu_contact_step(zeroVel, 1.0, 1.0, out) == 0);
            const auto res = zenith::physics::contactSweep({0, 0, 0}, {out[0], out[1], out[2]}, 1.0, 1.0);
            out[0] = res.normal;
            out[1] = res.across;
            out[2] = res.along;
        }
        const bool finite = std::isfinite(out[0]) && std::isfinite(out[1]) && std::isfinite(out[2]);
        double ratio = std::numeric_limits<double>::quiet_NaN();
        double error = std::numeric_limits<double>::quiet_NaN();
        if (finite)
        {
            evaluateBoundary(probe.impulse, out, ratio, error);
        }
        const bool within = finite && std::isfinite(error) && error < 1.e-12;
        if (strictSubnormal)
        {
            require(within);
        }
        std::cout << (i ? "," : "") << "{\"name\":\"" << probe.name << "\",\"cone_ratio\":";
        writeJsonNumber(ratio);
        std::cout << ",\"relative_kkt\":";
        writeJsonNumber(error);
        std::cout << ",\"within_1e12\":" << (within ? "true" : "false") << "}";
    }
    std::cout << "],";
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
        world.p.set(i, world.p[i] + ultra::renderValue(world.v[i] * ultra::dt));
        const auto rate = world.w[i];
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
    std::cout << ",\"corner_order_rollbacks\":" << world.orderRollbacks;
    require(previous < initial && maxGain <= 0 && world.hits > 100 && world.applied > 0);
}
} // namespace

int main(int argc, char **argv)
{
    bool strictSubnormal = false;
    for (int i = 1; i < argc; ++i)
    {
        if (std::strcmp(argv[i], "--strict-subnormal") == 0)
        {
            strictSubnormal = true;
        }
        else
        {
            throw std::runtime_error("unknown argument");
        }
    }
    std::cout << std::setprecision(17) << "{";
    const double exact = directions("bridge", [](double angle) {
        return slide(angle, false);
    });
    const double wrong = directions("box_limit", [](double angle) {
        return slide(angle, true);
    });
    const double native = directions("room_float", frameSlide);
    require(exact < 1.e-12 && wrong > .08 && native < 1.e-4);
    auto bodyScene = std::make_unique<body::Rigid>(true);
    const double translated = directions("translation", [&](double angle) {
        return translationSlide(*bodyScene, angle);
    });
    require(translated < 1.e-12);
    const int lanes = compareRates();
    std::cout << "\"translation_ticks\":240,\"translation_lanes\":" << lanes << ",";
    const double horizontal = directions("solid_horizontal", [](double angle) {
        return solveSlide(angle, {0, 1, 0});
    });
    const double inclined = directions("solid_inclined", [](double angle) {
        return solveSlide(angle, {.3f, .6f, .8f});
    });
    require(horizontal < 1.e-12 && inclined < 1.e-12);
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
    checkBoundaryScales(strictSubnormal);
    corner();
    std::cout << "}\n";
}
