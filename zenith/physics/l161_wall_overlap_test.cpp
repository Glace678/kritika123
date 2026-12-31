// 【模块职责】验证擂台墙体感知重合分离、墙角穿透残量回推与三后端确定性一致。
// 【上游入口与下游输出】直接包含 arena.hpp 独立编译运行，覆盖 TEST 5a/5b/5c、500 组对抗轨迹与 200 帧真实 Arena。
// 【线程模型与不变量】单线程确定性复核；所有严格算术路径满足无死锁、无穿模、不虚增 Contacts/Walls。
// 【安全修改指南（供人类与轻量 AI 阅读）】需以 -ffp-contract=off -fno-fast-math -fno-associative-math 编译并同时跑强制标量。
#include "arena.hpp"
#include <array>
#include <cmath>
#include <cstdint>
#include <iostream>
#include <stdexcept>
#include <string>

namespace
{
using namespace zenith::duel;

constexpr double kEdge = 12.0;
constexpr double kDiameter = 0.76;
constexpr double kTol = 1e-12;

void require(bool condition, const std::string &message)
{
    if (!condition)
    {
        throw std::runtime_error(message);
    }
}

double horizontalDistance(const Frame &frame)
{
    const double dx = frame.right.x - frame.left.x;
    const double dz = frame.right.z - frame.left.z;
    return std::sqrt(dx * dx + dz * dz);
}

bool inBounds(const Actor &actor)
{
    return std::abs(actor.x) <= kEdge && std::abs(actor.z) <= kEdge;
}

unsigned encodeInput(int x, int z, unsigned buttons)
{
    const unsigned ux = x < 0 ? 2u : static_cast<unsigned>(x);
    const unsigned uz = z < 0 ? 2u : static_cast<unsigned>(z);
    return ux | (uz << 2) | (buttons << 4);
}

uint32_t nextRand(uint32_t &state)
{
    state = state * 1664525u + 1013904223u;
    return state;
}

double randUnit(uint32_t &state)
{
    return static_cast<double>(nextRand(state) >> 8) / 16777216.0;
}

void test5aRightWallFrozenOverlap()
{
    Frame frame{};
    frame.left.x = kEdge;
    frame.left.z = 0.0;
    frame.left.state[Event] = Frozen;
    frame.right.x = kEdge;
    frame.right.z = 0.0;
    move(frame, 0);
    const double dist = horizontalDistance(frame);
    require(frame.left.x == kEdge && frame.left.z == 0.0, "TEST 5a: frozen left moved");
    require(inBounds(frame.right), "TEST 5a: right out of bounds");
    require(dist >= kDiameter - kTol, "TEST 5a: right wall deadlock dist=" + std::to_string(dist));
    require(frame.counts[Contacts] == 1, "TEST 5a: Contacts count mismatch");
    require(frame.counts[Walls] == 0, "TEST 5a: unexpected wall clamp");
}

void test5bSymmetricWallsAndCorners()
{
    const double coords[4][2] = {{kEdge, kEdge}, {kEdge, -kEdge}, {-kEdge, kEdge}, {-kEdge, -kEdge}};
    for (int frozenSeat = 0; frozenSeat <= 2; ++frozenSeat)
    {
        for (const auto &pt : coords)
        {
            Frame frame{};
            frame.left.x = pt[0];
            frame.left.z = pt[1];
            frame.right.x = pt[0];
            frame.right.z = pt[1];
            if (frozenSeat == 1)
            {
                frame.left.state[Event] = Frozen;
            }
            else if (frozenSeat == 2)
            {
                frame.right.state[Event] = Frozen;
            }
            move(frame, 0);
            const double dist = horizontalDistance(frame);
            require(inBounds(frame.left) && inBounds(frame.right), "TEST 5b: corner out of bounds");
            require(dist >= kDiameter - kTol, "TEST 5b: corner separation failed dist=" + std::to_string(dist));
            require(frame.counts[Contacts] == 1, "TEST 5b: Contacts inflated");
        }
    }
}

void test5cResidualPenetrationPushBack()
{
    // Both free pushing into top-right corner
    Frame corner{};
    corner.left.x = 11.8;
    corner.left.z = 11.8;
    corner.left.vx = 9.0;
    corner.left.vz = 9.0;
    corner.right.x = 12.0;
    corner.right.z = 12.0;
    corner.right.vx = 9.0;
    corner.right.vz = 9.0;
    move(corner, 0);
    require(inBounds(corner.left) && inBounds(corner.right), "TEST 5c-1: corner out of bounds");
    require(horizontalDistance(corner) >= kDiameter - kTol, "TEST 5c-1: residual penetration");
    require(corner.counts[Contacts] == 1, "TEST 5c-1: Contacts inflated");

    // Frozen actor pinning mobile actor against right wall / corner
    Frame pinned{};
    pinned.left.x = 11.9;
    pinned.left.z = 11.9;
    pinned.left.state[Event] = Frozen;
    pinned.right.x = 12.0;
    pinned.right.z = 12.0;
    move(pinned, 0);
    require(pinned.left.x == 11.9 && pinned.left.z == 11.9, "TEST 5c-2: frozen left moved");
    require(inBounds(pinned.right), "TEST 5c-2: right out of bounds");
    require(horizontalDistance(pinned) >= kDiameter - kTol, "TEST 5c-2: pinned corner residual");
    require(pinned.counts[Contacts] == 1, "TEST 5c-2: Contacts inflated");
}

void setupAdversarialCase(Frame &frame, int trial, uint32_t &rng)
{
    const int mode = trial % 5;
    const double sx = (trial & 1) ? -1.0 : 1.0;
    const double sz = (trial & 2) ? -1.0 : 1.0;
    if (mode == 0)
    {
        frame.left.x = kEdge;
        frame.left.z = (randUnit(rng) * 2.0 - 1.0) * kEdge;
        frame.left.state[Event] = Frozen;
        frame.right.x = kEdge;
        frame.right.z = frame.left.z;
        return;
    }
    if (mode == 1)
    {
        frame.right.x = -kEdge;
        frame.right.z = (randUnit(rng) * 2.0 - 1.0) * kEdge;
        frame.right.state[Event] = Frozen;
        frame.left.x = -kEdge;
        frame.left.z = frame.right.z;
        return;
    }
    if (mode == 2)
    {
        frame.left.x = sx * (kEdge - randUnit(rng) * 0.35);
        frame.left.z = sz * (kEdge - randUnit(rng) * 0.35);
        frame.left.state[Event] = Frozen;
        frame.right.x = sx * kEdge;
        frame.right.z = sz * kEdge;
        return;
    }
    if (mode == 3)
    {
        frame.left.x = sx * (kEdge - randUnit(rng) * 0.4);
        frame.left.z = sz * (kEdge - randUnit(rng) * 0.4);
        frame.right.x = sx * (kEdge - randUnit(rng) * 0.4);
        frame.right.z = sz * (kEdge - randUnit(rng) * 0.4);
        frame.left.vx = sx * 9.0;
        frame.left.vz = sz * 9.0;
        frame.right.vx = sx * 9.0;
        frame.right.vz = sz * 9.0;
        return;
    }
    frame.left.x = kEdge - randUnit(rng) * 0.25;
    frame.left.z = -kEdge;
    frame.right.x = kEdge;
    frame.right.z = -kEdge + randUnit(rng) * 0.25;
    frame.left.vx = 6.0;
    frame.right.vz = -6.0;
}

void testGroup3Adversarial500()
{
    uint32_t rng = 0x161cafe1u;
    int failures = 0;
    int deadlocks = 0;
    for (int trial = 0; trial < 500; ++trial)
    {
        Frame frame{};
        setupAdversarialCase(frame, trial, rng);
        move(frame, 0);
        const double dist = horizontalDistance(frame);
        if (!inBounds(frame.left) || !inBounds(frame.right) || dist < kDiameter - kTol)
        {
            failures++;
        }
        if (dist < 1e-6)
        {
            deadlocks++;
        }
    }
    require(failures == 0 && deadlocks == 0,
            "Group 3 failed: failures=" + std::to_string(failures) + " deadlocks=" + std::to_string(deadlocks));
}

unsigned buttonForTick(int tick, int dashPhase, int skillMod)
{
    if (tick % 25 == dashPhase)
    {
        return Dodge;
    }
    if (tick % skillMod == 0)
    {
        return Skill;
    }
    return 0u;
}

double readSnapshotDouble(const std::array<uint8_t, frameBytes> &snap, unsigned offset)
{
    uint64_t raw = 0;
    for (unsigned i = 0; i < 8; ++i)
    {
        raw |= static_cast<uint64_t>(snap[offset + i]) << (8 * i);
    }
    return zenith::bits::copy<double>(raw);
}

uint32_t readSnapshotU32(const std::array<uint8_t, frameBytes> &snap, unsigned offset)
{
    uint32_t raw = 0;
    for (unsigned i = 0; i < 4; ++i)
    {
        raw |= static_cast<uint32_t>(snap[offset + i]) << (8 * i);
    }
    return raw;
}

std::array<uint8_t, frameBytes> runCornerArena200(unsigned backend)
{
    Arena arena(1001, 2002, backend);
    std::array<uint8_t, frameBytes> snap{};
    for (int tick = 1; tick <= 200; ++tick)
    {
        const unsigned leftWord = encodeInput(1, 1, buttonForTick(tick, 0, 40));
        const unsigned rightWord = encodeInput(1, 1, buttonForTick(tick, 1, 45));
        require(arena.advance(leftWord, rightWord), "Arena 200: advance failed");
        require(arena.history(tick, snap.data(), snap.size()) == frameBytes, "Arena 200: history failed");
        const double lx = readSnapshotDouble(snap, 56);
        const double lz = readSnapshotDouble(snap, 64);
        const double ly = readSnapshotDouble(snap, 72);
        const double rx = readSnapshotDouble(snap, 184);
        const double rz = readSnapshotDouble(snap, 192);
        const double ry = readSnapshotDouble(snap, 200);
        require(std::abs(lx) <= kEdge && std::abs(lz) <= kEdge, "Arena 200: left out of bounds");
        require(std::abs(rx) <= kEdge && std::abs(rz) <= kEdge, "Arena 200: right out of bounds");
        if (std::abs(ly - ry) <= 1.0)
        {
            const double dist = std::sqrt((rx - lx) * (rx - lx) + (rz - lz) * (rz - lz));
            require(dist >= kDiameter - kTol, "Arena 200: penetration at tick " + std::to_string(tick));
        }
    }
    const uint32_t contacts = readSnapshotU32(snap, 12);
    const uint32_t walls = readSnapshotU32(snap, 44);
    require(contacts > 0 && contacts <= 200, "Arena 200: abnormal Contacts=" + std::to_string(contacts));
    require(walls > 0 && walls <= 800, "Arena 200: abnormal Walls=" + std::to_string(walls));
    return snap;
}

void testDeterminismAcrossBackends()
{
    const auto scalarSnap = runCornerArena200(0);
    for (unsigned mode = 1; mode <= 2; ++mode)
    {
        if (supported(mode))
        {
            const auto vecSnap = runCornerArena200(mode);
            require(vecSnap == scalarSnap, "Backend mismatch for mode " + std::to_string(mode));
        }
    }
}
} // namespace

int main()
{
    test5aRightWallFrozenOverlap();
    test5bSymmetricWallsAndCorners();
    test5cResidualPenetrationPushBack();
    testGroup3Adversarial500();
    testDeterminismAcrossBackends();
    std::cout << "l161_wall_overlap_test PASS (TEST 5a/5b/5c, Group 3 500/500, Arena 200, backends match)\n";
    return 0;
}
