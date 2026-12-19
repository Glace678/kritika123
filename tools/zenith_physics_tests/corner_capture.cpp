// 【模块职责】捕获实际 Solid 墙角夹具的完整 20 体运动与能量。
// 【上游入口与下游输出】标准冷验构建传挑战，输出每步原始速度和位置。
// 【线程模型与不变量】单写数值见证，不调用真实房间的重力/速度夹限。
// 【安全修改指南（供人类与轻量 AI 阅读）】只用自写刚体，不能冒充在线 NPC 或全局房间。
#include "contact_fixture.inc"
#include <bit>
#include <cstdint>
#include <cstdio>
#include <string_view>

namespace
{
constexpr int population = 20;
constexpr int frames = 5000;

template<typename Value>
void emit(const Value &item)
{
    if (std::fwrite(&item, sizeof(item), 1, stdout) != 1)
    {
        throw std::runtime_error("write failed");
    }
}

void initialize(ultra::Solid &world, ultra::Random &random)
{
    world.active = population;
    for (int body = 0; body < world.active; ++body)
    {
        world.p.set(body, {.065f + .137f * (body % 2), -.324f + .137f * (body / 4),
                           .065f + .137f * (body / 2 % 2)});
        world.v.set(body, {-.5f - .2f * random.next(), -.8f - .35f * random.next(), -.3f});
        world.w.set(body, {random.both(), random.both(), random.both()});
    }
}

std::uint32_t countContactBodies(const ultra::Solid &world)
{
    std::uint32_t seen = 0;
    for (int contact = 0; contact < world.count; ++contact)
    {
        const auto &entry = world.list[contact];
        seen |= 1U << entry.a;
        if (entry.b >= 0)
        {
            seen |= 1U << entry.b;
        }
    }
    return seen;
}

void emitFrame(const ultra::Solid &world, std::uint32_t tick)
{
    emit(tick);
    emit(std::uint32_t(world.count));
    emit(countContactBodies(world));
    std::uint32_t asleep = 0;
    for (int body = 0; body < world.active; ++body)
    {
        asleep += unsigned(world.sleep[body]);
    }
    emit(asleep);
    emit(world.unstable);
    emit(world.applied);
    emit(world.orderRollbacks);
    emit(world.orderedEnergy());
    for (int i = 0; i < world.active; ++i)
    {
        const auto p = world.p[i];
        const auto v = world.v[i];
        const auto w = world.w[i];
        const float position[]{p.x, p.y, p.z};
        const double motion[]{v.x, v.y, v.z, w.x, w.y, w.z};
        emit(position);
        emit(motion);
    }
}

void observe(std::string_view challenge, bool external)
{
    static_assert(std::endian::native == std::endian::little);
    static_assert(sizeof(float) == 4 && sizeof(double) == 8);
    ultra::Random random{89};
    auto instance = std::make_unique<ultra::Solid>(random);
    auto &world = *instance;
    initialize(world, random);
    const char magic[]{'K', '2', '0', 'H'};
    const auto ticks = external ? 2U : unsigned(frames);
    emit(magic);
    for (char digit : challenge)
    {
        emit(digit);
    }
    emit(std::uint32_t(population));
    emit(ticks);
    for (int i = 0; i < world.active; ++i)
    {
        emit(world.massInv[i]);
        emit(world.inertia[i]);
    }
    emitFrame(world, 0);
    for (std::uint32_t tick = 1; tick <= ticks; ++tick)
    {
        cornerTick(world);
        if (external && tick == 1)
        {
            world.impulse(0, {}, ultra::Motion{20., 0., 0.});
        }
        emitFrame(world, tick);
    }
    if (std::fflush(stdout) != 0)
    {
        throw std::runtime_error("flush failed");
    }
}
} // namespace

int main(int argc, char **argv)
{
    if (argc < 2 || argc > 3)
    {
        return 2;
    }
    const std::string_view challenge = argv[1];
    if (challenge.size() != 64 || challenge.find_first_not_of("0123456789abcdef") != challenge.npos)
    {
        return 3;
    }
    const bool external = argc == 3 && std::string_view(argv[2]) == "external-kick";
    if (argc == 3 && !external)
    {
        return 4;
    }
    observe(challenge, external);
    return 0;
}
