// 【模块职责】生成 C++/Python/Java 三语言逐比特对拍样本、1 ULP 负对照与污染 MXCSR 监控基线。
// 【上游入口与下游输出】链接 libkritika_physics_next.so，写出 L162TRI1 原始小端二进制快照或 MXCSR JSON。
// 【线程模型与不变量】单进程单线程；严格关闭浮点收缩与重排，MXCSR 探针执行后无条件恢复原控制字。
// 【安全修改指南（供人类与轻量 AI 阅读）】变更二进制记录布局须同步 L162JavaOracleBridge.java 与 Python 门禁。
#include "zenith_bridge.h"
#include <algorithm>
#include <array>
#include <bit>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <limits>
#include <random>
#include <stdexcept>
#include <string>
#if defined(__SSE2__)
#include <xmmintrin.h>
#endif

static_assert(sizeof(KpuWaterCell) == 32, "KpuWaterCell layout mismatch");
static_assert(sizeof(KpuMovingHull) == 120, "KpuMovingHull layout mismatch");
static_assert(offsetof(KpuMovingHull, center) == 16, "KpuMovingHull center offset mismatch");
static_assert(sizeof(KpuSweepResult) == 80, "KpuSweepResult layout mismatch");

namespace
{
constexpr uint32_t kWaterW = 4, kWaterH = 4, kWaterCells = 16, kHullVerts = 8;

struct ContactCase { double vel[3]{}, mass = 1.0, friction = 0.5, impIn[3]{}, impOut[3]{}; int32_t ret = 0; };
struct WaterCase { double spacing = 0.25, seconds = 0.002; std::array<KpuWaterCell, kWaterCells> in{}, out{}; int32_t ret = 0; };
struct RotationCase { double stateIn[7]{}, principal[3]{}, seconds = 0.01, stateOut[7]{}; int32_t ret = 0; };
struct HullInput { std::array<double, kHullVerts * 3> xyz{}; double center[3]{}, velocity[3]{}, rotation[4]{1, 0, 0, 0}, angular[3]{}; };
struct SweepCase { HullInput a{}, b{}; double seconds = 1.0 / 120.0, skin = 0.0; int32_t ret = 0; KpuSweepResult out{}; };

uint64_t toOrderedBits(double v)
{
    const uint64_t u = std::bit_cast<uint64_t>(v);
    return (u & 0x8000000000000000ULL) ? ~u : (u | 0x8000000000000000ULL);
}

uint64_t ulpDistance(double a, double b)
{
    if (std::bit_cast<uint64_t>(a) == std::bit_cast<uint64_t>(b)) { return 0; }
    const uint64_t oa = toOrderedBits(a), ob = toOrderedBits(b);
    return oa > ob ? (oa - ob) : (ob - oa);
}

double perturbOneUlp(double value)
{
    return std::nextafter(value, std::copysign(std::numeric_limits<double>::infinity(), value));
}

double uniform(std::mt19937_64 &rng, double lo, double hi)
{
    return std::uniform_real_distribution<double>(lo, hi)(rng);
}

template <class T> void writeRaw(std::ostream &os, const T &v)
{
    os.write(reinterpret_cast<const char *>(&v), sizeof(T));
}
void writeDouble(std::ostream &os, double v) { writeRaw(os, std::bit_cast<uint64_t>(v)); }
void writeDoubles(std::ostream &os, const double *ptr, size_t n)
{
    for (size_t i = 0; i < n; ++i) { writeDouble(os, ptr[i]); }
}
uint32_t scenarioTag(uint64_t seed)
{
    const uint64_t mod = seed % 16;
    return (mod >= 1 && mod <= 6) ? static_cast<uint32_t>(mod) : 0U;
}

ContactCase buildContact(uint64_t seed, uint32_t tag)
{
    std::mt19937_64 rng(seed ^ 0xA1B2C3D40001ULL);
    ContactCase c{};
    c.mass = std::pow(10.0, uniform(rng, -2.0, 2.0));
    c.friction = std::pow(10.0, uniform(rng, -2.0, 1.5));
    if (tag == 1)
    {
        c.vel[0] = -uniform(rng, 300.0, 1200.0);
        c.vel[1] = uniform(rng, -500.0, 500.0);
        c.vel[2] = uniform(rng, -500.0, 500.0);
    }
    else if (tag == 2) { c.vel[0] = -0.0; c.vel[2] = -0.0; }
    else if (tag == 5)
    {
        c.vel[0] = -uniform(rng, 0.5, 5.0);
        c.vel[1] = 1.0e-310 * uniform(rng, -1.0, 1.0);
        c.vel[2] = -1.0e-312;
    }
    else if (tag == 6)
    {
        c.vel[0] = -uniform(rng, 5.0, 80.0);
        c.vel[1] = uniform(rng, -40.0, 40.0);
        c.vel[2] = uniform(rng, -40.0, 40.0);
        c.impIn[0] = uniform(rng, 1.0, 50.0);
        c.impIn[1] = uniform(rng, -20.0, 20.0);
        c.impIn[2] = uniform(rng, -20.0, 20.0);
    }
    else
    {
        const double scale = std::pow(10.0, uniform(rng, -3.0, 3.0));
        for (int i = 0; i < 3; ++i)
        {
            c.vel[i] = scale * uniform(rng, -1.0, 1.0);
            c.impIn[i] = scale * uniform(rng, -1.0, 1.0);
        }
    }
    return c;
}

WaterCase buildWater(uint64_t seed, uint32_t tag)
{
    std::mt19937_64 rng(seed ^ 0xA1B2C3D40002ULL);
    WaterCase w{};
    for (uint32_t i = 0; i < kWaterCells; ++i)
    {
        if (tag == 4 && i < kWaterCells / 2)
        {
            w.in[i] = {100.0, 0.0, -0.0, 0.0};
            w.spacing = 2.0;
            w.seconds = 0.0005;
        }
        else if (tag == 4)
        {
            const double h = (i % 2 == 0) ? 0.0 : 1.0e-10;
            w.in[i] = {h, (h > 0.0) ? -0.0 : 0.0, 0.0, -0.0};
        }
        else if (tag == 2) { w.in[i] = {0.25, -0.0, 0.0, -0.1}; }
        else if (tag == 5) { w.in[i] = {uniform(rng, 0.05, 0.8), 1.0e-310, -1.0e-311, uniform(rng, -0.2, 0.2)}; }
        else
        {
            const double bed = uniform(rng, -0.5, 0.5);
            const double h = std::max(0.0, 0.35 - bed + 0.2 * uniform(rng, -1.0, 1.0));
            const double vx = (h > 0.0) ? uniform(rng, -1.5, 1.5) : 0.0;
            const double vz = (h > 0.0) ? uniform(rng, -1.5, 1.5) : 0.0;
            w.in[i] = {h, h * vx, h * vz, bed};
        }
    }
    return w;
}

void randomUnitQuat(std::mt19937_64 &rng, double q[4])
{
    for (int i = 0; i < 4; ++i) { q[i] = uniform(rng, -1.0, 1.0); }
    const double n = std::sqrt(q[0] * q[0] + q[1] * q[1] + q[2] * q[2] + q[3] * q[3]);
    for (int i = 0; i < 4; ++i) { q[i] = (n > 1.0e-9) ? (q[i] / n) : (i == 0 ? 1.0 : 0.0); }
}

RotationCase buildRotation(uint64_t seed, uint32_t tag)
{
    std::mt19937_64 rng(seed ^ 0xA1B2C3D40003ULL);
    RotationCase r{};
    randomUnitQuat(rng, r.stateIn);
    const double a = std::pow(uniform(rng, 0.3, 2.0), 2.0);
    const double b = std::pow(uniform(rng, 0.3, 2.0), 2.0);
    const double c = std::pow(uniform(rng, 0.3, 2.0), 2.0);
    r.principal[0] = b + c;
    r.principal[1] = a + c;
    r.principal[2] = a + b;
    double speed = uniform(rng, 0.1, 4.0);
    if (tag == 2) { speed = 0.0; }
    else if (tag == 5) { speed = 1.0e-310; }
    else if (tag == 1) { speed = uniform(rng, 15.0, 35.0); }
    r.seconds = (tag == 6) ? -uniform(rng, 0.001, 0.015) : uniform(rng, 0.001, 0.015);
    for (int i = 0; i < 3; ++i) { r.stateIn[4 + i] = r.principal[i] * speed * uniform(rng, -1.0, 1.0); }
    return r;
}

void fillBox(HullInput &h, double hx, double hy, double hz)
{
    for (uint32_t i = 0; i < kHullVerts; ++i)
    {
        h.xyz[3 * i + 0] = (i & 1U) ? hx : -hx;
        h.xyz[3 * i + 1] = (i & 2U) ? hy : -hy;
        h.xyz[3 * i + 2] = (i & 4U) ? hz : -hz;
    }
}

SweepCase buildSweep(uint64_t seed, uint32_t tag)
{
    std::mt19937_64 rng(seed ^ 0xA1B2C3D40004ULL);
    SweepCase s{};
    s.skin = ((rng() & 1ULL) == 0ULL) ? 0.0 : uniform(rng, 0.0, 0.002);
    fillBox(s.a, uniform(rng, 0.01, 0.08), uniform(rng, 0.01, 0.08), uniform(rng, 0.01, 0.08));
    fillBox(s.b, uniform(rng, 0.001, 0.02), 0.6, 0.6);
    if (tag == 2 || tag == 3)
    {
        s.a.center[0] = (tag == 2) ? -0.5 : -0.05;
        s.a.center[1] = (tag == 2) ? 0.0 : 0.59;
        s.a.velocity[0] = (tag == 2) ? 0.0 : 12.0;
        s.a.velocity[1] = (tag == 2) ? 0.0 : 1.0e-7;
        return s;
    }
    randomUnitQuat(rng, s.a.rotation);
    randomUnitQuat(rng, s.b.rotation);
    if (tag == 1)
    {
        s.a.center[0] = -uniform(rng, 0.8, 1.8);
        s.a.velocity[0] = uniform(rng, 300.0, 900.0);
        s.b.velocity[0] = uniform(rng, -25.0, 25.0);
        return s;
    }
    s.a.center[0] = -uniform(rng, 0.15, 1.5);
    s.a.center[1] = uniform(rng, -0.2, 0.2);
    s.a.velocity[0] = uniform(rng, 30.0, 320.0);
    s.a.velocity[1] = (tag == 5) ? 1.0e-310 : uniform(rng, -10.0, 10.0);
    s.a.angular[2] = uniform(rng, -30.0, 30.0);
    s.b.angular[0] = uniform(rng, -20.0, 20.0);
    return s;
}

void runContact(ContactCase &c)
{
    std::copy_n(c.impIn, 3, c.impOut);
    c.ret = kpu_contact_step(c.vel, c.mass, c.friction, c.impOut);
}
void runWater(WaterCase &w)
{
    std::array<KpuWaterCell, kWaterCells> scratch{};
    w.out = w.in;
    w.ret = kpu_water_step(w.out.data(), kWaterW, kWaterH, w.spacing, w.seconds, scratch.data(), kWaterCells);
}
void runRotation(RotationCase &r)
{
    std::copy_n(r.stateIn, 7, r.stateOut);
    r.ret = kpu_rotation_step(r.stateOut, r.principal, r.seconds);
}
KpuMovingHull toNativeHull(const HullInput &h)
{
    KpuMovingHull n{};
    n.xyz = h.xyz.data();
    n.count = kHullVerts;
    std::copy_n(h.center, 3, n.center);
    std::copy_n(h.velocity, 3, n.velocity);
    std::copy_n(h.rotation, 4, n.rotation);
    std::copy_n(h.angular, 3, n.angular);
    return n;
}
void runSweep(SweepCase &s)
{
    s.out = {};
    const KpuMovingHull a = toNativeHull(s.a), b = toNativeHull(s.b);
    s.ret = kpu_hull_sweep(&a, &b, s.seconds, s.skin, &s.out);
}
void writeCells(std::ostream &os, const std::array<KpuWaterCell, kWaterCells> &cells)
{
    for (const auto &c : cells) { writeDouble(os, c.h); writeDouble(os, c.hu); writeDouble(os, c.hv); writeDouble(os, c.bed); }
}
void writeHull(std::ostream &os, const HullInput &h)
{
    writeRaw<uint32_t>(os, kHullVerts);
    writeRaw<uint32_t>(os, 0);
    writeDoubles(os, h.xyz.data(), h.xyz.size());
    writeDoubles(os, h.center, 3);
    writeDoubles(os, h.velocity, 3);
    writeDoubles(os, h.rotation, 4);
    writeDoubles(os, h.angular, 3);
}

void emitRecord(std::ostream &os, uint64_t seed, uint32_t entry, uint64_t scenarioSeq, bool perturb)
{
    const uint32_t tag = scenarioTag(scenarioSeq);
    writeRaw(os, seed);
    writeRaw(os, entry);
    writeRaw(os, tag);
    if (entry == 0)
    {
        auto c = buildContact(seed, tag);
        runContact(c);
        if (perturb) { c.impOut[0] = perturbOneUlp(c.impOut[0]); }
        writeDoubles(os, c.vel, 3); writeDouble(os, c.mass); writeDouble(os, c.friction);
        writeDoubles(os, c.impIn, 3); writeRaw(os, c.ret); writeRaw<uint32_t>(os, 0);
        writeDoubles(os, c.impOut, 3);
        return;
    }
    if (entry == 1)
    {
        auto w = buildWater(seed, tag);
        runWater(w);
        if (perturb) { w.out[0].h = perturbOneUlp(w.out[0].h); }
        writeRaw(os, kWaterW); writeRaw(os, kWaterH); writeDouble(os, w.spacing); writeDouble(os, w.seconds);
        writeCells(os, w.in); writeRaw(os, w.ret); writeRaw<uint32_t>(os, 0); writeCells(os, w.out);
        return;
    }
    if (entry == 2)
    {
        auto r = buildRotation(seed, tag);
        runRotation(r);
        if (perturb) { r.stateOut[0] = perturbOneUlp(r.stateOut[0]); }
        writeDoubles(os, r.stateIn, 7); writeDoubles(os, r.principal, 3); writeDouble(os, r.seconds);
        writeRaw(os, r.ret); writeRaw<uint32_t>(os, 0); writeDoubles(os, r.stateOut, 7);
        return;
    }
    auto s = buildSweep(seed, tag);
    runSweep(s);
    if (perturb) { s.out.fraction = perturbOneUlp(s.out.fraction); }
    writeHull(os, s.a); writeHull(os, s.b); writeDouble(os, s.seconds); writeDouble(os, s.skin);
    writeRaw(os, s.ret); writeRaw(os, s.out.advances); writeRaw(os, s.out.gjk); writeRaw<uint32_t>(os, 0);
    writeDouble(os, s.out.fraction); writeDoubles(os, s.out.normal, 3);
    writeDoubles(os, s.out.point, 3); writeDouble(os, s.out.lower); writeDouble(os, s.out.upper);
}

template <class Fn> void runPolluted(Fn &&fn)
{
#if defined(__SSE2__)
    const unsigned orig = _mm_getcsr();
    _mm_setcsr((orig | 0x8040u | 0x4000u) & ~0x2000u);
    fn();
    _mm_setcsr(orig);
#else
    fn();
#endif
}

uint64_t maxArrayUlp(const double *a, const double *b, size_t n)
{
    uint64_t best = 0;
    for (size_t i = 0; i < n; ++i) { best = std::max(best, ulpDistance(a[i], b[i])); }
    return best;
}

struct MxcsrDiff { uint64_t maxUlp = 0; bool statusMismatch = false; };

MxcsrDiff probeEntryMxcsr(uint32_t entry, uint64_t seed)
{
    const uint32_t tag = scenarioTag(seed);
    if (entry == 0)
    {
        auto a = buildContact(seed, tag), b = a;
        runContact(a); runPolluted([&] { runContact(b); });
        return {maxArrayUlp(a.impOut, b.impOut, 3), a.ret != b.ret};
    }
    if (entry == 1)
    {
        auto a = buildWater(seed, tag), b = a;
        runWater(a); runPolluted([&] { runWater(b); });
        uint64_t best = 0;
        for (size_t i = 0; i < kWaterCells; ++i)
        {
            best = std::max({best, ulpDistance(a.out[i].h, b.out[i].h), ulpDistance(a.out[i].hu, b.out[i].hu),
                             ulpDistance(a.out[i].hv, b.out[i].hv), ulpDistance(a.out[i].bed, b.out[i].bed)});
        }
        return {best, a.ret != b.ret};
    }
    if (entry == 2)
    {
        auto a = buildRotation(seed, tag), b = a;
        runRotation(a); runPolluted([&] { runRotation(b); });
        return {maxArrayUlp(a.stateOut, b.stateOut, 7), a.ret != b.ret};
    }
    auto a = buildSweep(seed, tag), b = a;
    runSweep(a); runPolluted([&] { runSweep(b); });
    const uint64_t ulp = std::max({ulpDistance(a.out.fraction, b.out.fraction), maxArrayUlp(a.out.normal, b.out.normal, 3),
                                   maxArrayUlp(a.out.point, b.out.point, 3), ulpDistance(a.out.lower, b.out.lower),
                                   ulpDistance(a.out.upper, b.out.upper)});
    const bool statusMismatch = (a.ret != b.ret) || (a.out.advances != b.out.advances) || (a.out.gjk != b.out.gjk);
    return {ulp, statusMismatch};
}

void runMxcsrMonitor(uint32_t perEntry)
{
    const char *names[4] = {"kpu_contact_step", "kpu_water_step", "kpu_rotation_step", "kpu_hull_sweep"};
    std::cout << "{\"mxcsr_mask\":\"0x8040 | 0x4000\",\"sse2_active\":"
#if defined(__SSE2__)
              << "true,\"entries\":{";
#else
              << "false,\"entries\":{";
#endif
    for (uint32_t e = 0; e < 4; ++e)
    {
        uint32_t mismatched = 0;
        uint64_t maxUlp = 0, firstSeed = 0;
        for (uint32_t i = 0; i < perEntry; ++i)
        {
            const uint64_t seed = 100000ULL + e * 10000ULL + i;
            const MxcsrDiff diff = probeEntryMxcsr(e, seed);
            if (diff.maxUlp > 0 || diff.statusMismatch)
            {
                if (mismatched++ == 0) { firstSeed = seed; }
                maxUlp = std::max(maxUlp, diff.maxUlp);
            }
        }
        const bool ok = (mismatched == 0);
        std::cout << (e ? "," : "") << "\"" << names[e] << "\":{\"samples_tested\":" << perEntry
                  << ",\"bit_identical\":" << (ok ? "true" : "false") << ",\"mismatched_samples\":" << mismatched
                  << ",\"max_ulp_diff\":" << maxUlp << ",\"first_mismatch_seed\":";
        if (ok) { std::cout << "null"; } else { std::cout << firstSeed; }
        std::cout << ",\"status\":\"" << (ok ? "ok" : "monitor_warning") << "\"}";
    }
    std::cout << "}}\n";
}

void writeHeader(std::ostream &os, uint32_t count, uint32_t flags)
{
    os.write("L162TRI1", 8);
    writeRaw<uint32_t>(os, 1); writeRaw(os, count); writeRaw(os, flags); writeRaw<uint32_t>(os, 0);
}
} // namespace

int main(int argc, char **argv)
{
    std::string mode, outPath;
    uint32_t samples = 5120, entry = 0;
    uint64_t singleSeed = 0;
    bool hasSeed = false;
    for (int i = 1; i < argc; ++i)
    {
        const std::string a = argv[i];
        if (a == "--generate" && i + 1 < argc) { mode = "generate"; outPath = argv[++i]; }
        else if (a == "--perturb-1ulp" && i + 1 < argc) { mode = "perturb"; outPath = argv[++i]; }
        else if (a == "--mxcsr-monitor") { mode = "mxcsr"; }
        else if (a == "--samples" && i + 1 < argc) { samples = static_cast<uint32_t>(std::stoul(argv[++i])); }
        else if (a == "--entry" && i + 1 < argc) { entry = static_cast<uint32_t>(std::stoul(argv[++i])); }
        else if (a == "--seed" && i + 1 < argc) { singleSeed = std::stoull(argv[++i]); hasSeed = true; }
    }
    if (mode == "mxcsr") { runMxcsrMonitor(64); return 0; }
    if (mode != "generate" && mode != "perturb")
    {
        std::cerr << "usage: l162_trilang_oracle --generate|--perturb-1ulp <path> | --mxcsr-monitor\n";
        return 2;
    }
    std::ofstream os(outPath, std::ios::binary | std::ios::trunc);
    if (!os) { throw std::runtime_error("cannot open output"); }
    if (mode == "perturb")
    {
        writeHeader(os, 1, 1);
        const uint64_t seed = hasSeed ? singleSeed : (777000ULL + entry);
        emitRecord(os, seed, entry % 4, seed, true);
        return 0;
    }
    const uint32_t total = hasSeed ? 4U : samples;
    writeHeader(os, total, 0);
    for (uint32_t i = 0; i < total; ++i)
    {
        const uint64_t seed = hasSeed ? singleSeed : (1ULL + i);
        const uint64_t seq = hasSeed ? singleSeed : static_cast<uint64_t>(i / 4);
        emitRecord(os, seed, i % 4, seq, false);
    }
    return 0;
}
