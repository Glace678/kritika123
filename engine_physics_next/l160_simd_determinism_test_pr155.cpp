// 【模块职责】提供 L160 确定性与变帧率全链路回归门禁，覆盖凸体/接触数值守卫与双库衣物比对。
// 【上游入口与下游输出】直接调用 convex.cpp 与 contact_frame.hpp，并可选经 dlopen 加载两份 libkritika_physics_next.so。
// 【线程模型与不变量】单进程单线程；零第三方依赖，在严格浮点标志下保证跨优化与跨架构位级一致。
// 【安全修改指南（供人类与轻量 AI 阅读）】不修改原版物理常数；变更守卫或哈希输入后须复跑 -O0/-O2/-O3/-O3 -mfma 与双库对照。
#include "contact_frame.hpp"
#include "kritika_phys_next.h"
#include "zenith_bridge.h"
#include <array>
#include <bit>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <dlfcn.h>
#include <limits>
#include <vector>

namespace
{
constexpr std::uint64_t kFnvOffset = 14695981039346656037ULL;
constexpr std::uint64_t kFnvPrime = 1099511628211ULL;

void foldBytes(std::uint64_t &hash, const void *data, std::size_t bytes)
{
    const auto *p = static_cast<const std::uint8_t *>(data);
    for (std::size_t i = 0; i < bytes; ++i)
    {
        hash ^= p[i];
        hash *= kFnvPrime;
    }
}

void foldU32(std::uint64_t &hash, std::uint32_t v) { foldBytes(hash, &v, sizeof(v)); }
void foldFloat(std::uint64_t &hash, float v) { foldU32(hash, std::bit_cast<std::uint32_t>(v)); }
void foldDouble(std::uint64_t &hash, double v)
{
    const auto bits = std::bit_cast<std::uint64_t>(v);
    foldBytes(hash, &bits, sizeof(bits));
}

std::array<float, 24> makeCube(float ox, float oy, float oz, float half)
{
    std::array<float, 24> v{};
    for (int i = 0; i < 8; ++i)
    {
        v[3 * i + 0] = ox + ((i & 1) ? half : -half);
        v[3 * i + 1] = oy + ((i & 2) ? half : -half);
        v[3 * i + 2] = oz + ((i & 4) ? half : -half);
    }
    return v;
}

bool guardConvexNullAndBounds()
{
    const auto cube = makeCube(0.f, 0.f, 0.f, 0.5f);
    float out[4]{};
    return kp_convex(nullptr, 8, cube.data(), 8, out) == -1
        && kp_convex(cube.data(), 8, nullptr, 8, out) == -1
        && kp_convex(cube.data(), 8, cube.data(), 8, nullptr) == -1
        && kp_convex(cube.data(), 3, cube.data(), 8, out) == -1
        && kp_convex(cube.data(), 8, cube.data(), 3, out) == -1
        && kp_convex(cube.data(), 65537, cube.data(), 8, out) == -1;
}

bool guardConvexNanInf()
{
    const auto valid = makeCube(0.f, 0.f, 0.f, 0.5f);
    auto withNan = valid;
    auto withInf = valid;
    withNan[7] = std::numeric_limits<float>::quiet_NaN();
    withInf[11] = std::numeric_limits<float>::infinity();
    float out[4]{};
    return kp_convex(withNan.data(), 8, valid.data(), 8, out) == -1
        && kp_convex(valid.data(), 8, withNan.data(), 8, out) == -1
        && kp_convex(withInf.data(), 8, valid.data(), 8, out) == -1
        && kp_convex(valid.data(), 8, withInf.data(), 8, out) == -1;
}

bool guardConvexSeparated()
{
    const auto a = makeCube(0.f, 0.f, 0.f, 0.5f);
    const auto b = makeCube(1.5f, 0.02f, 0.03f, 0.5f);
    float out[4]{};
    return kp_convex(a.data(), 8, b.data(), 8, out) == 0;
}

bool guardConvexOverlapDepth()
{
    const auto a = makeCube(0.f, 0.f, 0.f, 0.5f);
    const auto b = makeCube(0.6f, 0.02f, 0.03f, 0.5f);
    float out[4]{};
    if (kp_convex(a.data(), 8, b.data(), 8, out) != 1) return false;
    const V n{out[0], out[1], out[2]};
    return finite(n) && std::isfinite(out[3])
        && std::abs(mag2(n) - 1.f) < 1.e-4f && std::abs(out[3] - 0.4f) < 1.e-4f;
}

bool guardConvexDegenerate()
{
    const std::array<float, 12> flat{0.f, 0.f, 0.f, 1.f, 0.f, 0.f, 0.f, 1.f, 0.f, 1.f, 1.f, 0.f};
    const auto cube = makeCube(0.f, 0.f, 0.f, 0.5f);
    float out[4]{0.f, 0.f, 0.f, 0.f};
    const int hit = kp_convex(flat.data(), 4, cube.data(), 8, out);
    return (hit == 0 || hit == 1 || hit == -2) && std::isfinite(out[0])
        && std::isfinite(out[1]) && std::isfinite(out[2]) && std::isfinite(out[3]);
}

bool guardConvexDeterministicSweep(std::uint64_t &hash)
{
    const auto base = makeCube(0.f, 0.f, 0.f, 0.5f);
    for (int k = 1; k <= 16; ++k)
    {
        const float dx = static_cast<float>(k) * 0.0625f;
        const auto other = makeCube(dx, 0.03125f, -0.015625f, 0.5f);
        float out[4]{0.f, 0.f, 0.f, 0.f};
        const int hit = kp_convex(base.data(), 8, other.data(), 8, out);
        if (hit < 0 || !std::isfinite(out[0]) || !std::isfinite(out[1])
            || !std::isfinite(out[2]) || !std::isfinite(out[3]))
        {
            return false;
        }
        foldU32(hash, static_cast<std::uint32_t>(hit));
        for (float val : out) foldFloat(hash, val);
    }
    return true;
}

bool guardContactOrthonormal()
{
    const std::array<V, 8> normals{{
        {1.f, 0.f, 0.f}, {-1.f, 0.f, 0.f}, {0.f, 1.f, 0.f}, {0.f, -1.f, 0.f},
        {0.f, 0.f, 1.f}, {0.f, 0.f, -1.f}, {0.8f, 0.6f, 0.f}, {0.75f, 0.5f, 0.4330127f},
    }};
    for (const V raw : normals)
    {
        const V n = unit(raw);
        const auto f = body::ContactFrame::from(n);
        if (!finite(f.across) || !finite(f.alongPlane)) return false;
        if (std::abs(mag2(f.across) - 1.f) > 1.e-5f || std::abs(mag2(f.alongPlane) - 1.f) > 1.e-5f
            || std::abs(dot(n, f.across)) > 1.e-5f || std::abs(dot(n, f.alongPlane)) > 1.e-5f
            || std::abs(dot(f.across, f.alongPlane)) > 1.e-5f)
        {
            return false;
        }
    }
    return true;
}

bool guardContactZeroNormalSafe()
{
    const auto f = body::ContactFrame::from({0.f, 0.f, 0.f});
    return finite(f.across) && finite(f.alongPlane);
}

bool guardContactConeBound()
{
    const V n{0.f, 1.f, 0.f};
    const auto f = body::ContactFrame::from(n);
    const std::array<V, 4> velocities{{
        {3.f, -2.f, 4.f}, {-5.f, -0.5f, 2.f}, {0.1f, -4.f, -0.1f}, {8.f, -0.25f, -6.f},
    }};
    for (const V vel : velocities)
    {
        float comp = 0.f;
        V shear{0.f, 0.f, 0.f};
        const V delta = f.update(n, vel, 1.0, comp, shear);
        const float tangent = std::sqrt(mag2(shear));
        if (!finite(delta) || !finite(shear) || !std::isfinite(comp)
            || comp < 0.f || tangent > 0.55f * comp + 1.e-5f)
        {
            return false;
        }
    }
    return true;
}

bool guardContactPolarSeparation()
{
    const V n{0.f, 1.f, 0.f};
    const auto f = body::ContactFrame::from(n);
    float comp = 0.f;
    V shear{0.f, 0.f, 0.f};
    const V delta = f.update(n, {0.2f, 5.f, -0.1f}, 1.0, comp, shear);
    return finite(delta) && comp == 0.f && mag2(shear) == 0.f;
}

bool guardContactEnergyDecay()
{
    const V n{0.f, 1.f, 0.f};
    const auto f = body::ContactFrame::from(n);
    V vel{3.f, 0.f, 4.f};
    float prevEnergy = mag2(vel);
    for (int tick = 0; tick < 64; ++tick)
    {
        vel.y -= 9.81f / 120.f;
        float comp = 0.f;
        V shear{0.f, 0.f, 0.f};
        for (int pass = 0; pass < 4; ++pass) vel += f.update(n, vel, 1.0, comp, shear);
        const float horiz = vel.x * vel.x + vel.z * vel.z;
        if (!finite(vel) || horiz > prevEnergy + 1.e-5f) return false;
        prevEnergy = horiz;
    }
    return prevEnergy < 25.f;
}

bool guardContactDeterministicSweep(std::uint64_t &hash)
{
    const V n = unit({0.3f, 0.8f, 0.5f});
    const auto f = body::ContactFrame::from(n);
    float comp = 0.25f;
    V shear{0.05f, -0.02f, 0.03f};
    for (int i = 0; i < 32; ++i)
    {
        const float t = static_cast<float>(i - 16) * 0.25f;
        const V vel{t, -1.5f + 0.0625f * static_cast<float>(i), -0.5f * t};
        const V delta = f.update(n, vel, 0.75, comp, shear);
        if (!finite(delta) || !finite(shear) || !std::isfinite(comp)) return false;
        foldFloat(hash, delta.x);
        foldFloat(hash, delta.y);
        foldFloat(hash, delta.z);
        foldFloat(hash, comp);
        const zenith::physics::ContactVector speed{static_cast<double>(t) * -0.5, static_cast<double>(t), 0.25};
        const zenith::physics::ContactVector prior{static_cast<double>(comp), 0.1, -0.1};
        const auto res = zenith::physics::contactSweep(speed, prior, 0.75, 0.55);
        foldDouble(hash, res.normal);
        foldDouble(hash, res.across);
        foldDouble(hash, res.along);
    }
    return true;
}

bool runNumericGuards(std::uint64_t &hash)
{
    struct Case { const char *name; bool ok; };
    const std::array<Case, 12> cases{{
        {"01_convex_null_and_bounds", guardConvexNullAndBounds()},
        {"02_convex_nan_inf_reject", guardConvexNanInf()},
        {"03_convex_separated", guardConvexSeparated()},
        {"04_convex_overlap_depth", guardConvexOverlapDepth()},
        {"05_convex_degenerate", guardConvexDegenerate()},
        {"06_convex_determinism_sweep", guardConvexDeterministicSweep(hash)},
        {"07_contact_orthonormal", guardContactOrthonormal()},
        {"08_contact_zero_normal_safe", guardContactZeroNormalSafe()},
        {"09_contact_cone_bound", guardContactConeBound()},
        {"10_contact_polar_separation", guardContactPolarSeparation()},
        {"11_contact_energy_decay", guardContactEnergyDecay()},
        {"12_contact_determinism_sweep", guardContactDeterministicSweep(hash)},
    }};
    bool allOk = true;
    for (const auto &c : cases)
    {
        std::printf("[%s] %s\n", c.ok ? "PASS" : "FAIL", c.name);
        allOk = allOk && c.ok;
    }
    return allOk;
}

struct FabricApi
{
    void *handle = nullptr;
    KpuFabric *(*create)(const KpuFabricPose *) = nullptr;
    int (*due)(const KpuFabric *, std::uint64_t, std::uint32_t) = nullptr;
    int (*advance)(KpuFabric *, const KpuFabricPose *, std::uint32_t) = nullptr;
    int (*read)(const KpuFabric *, KpuFabricFrame *, std::uint32_t) = nullptr;
    void (*release)(KpuFabric *) = nullptr;

    ~FabricApi()
    {
        if (handle) dlclose(handle);
    }

    template <class Fn> bool bind(const char *symbol, Fn &fn)
    {
        void *addr = dlsym(handle, symbol);
        if (!addr)
        {
            std::fprintf(stderr, "dlsym(%s) failed: %s\n", symbol, dlerror());
            return false;
        }
        fn = reinterpret_cast<Fn>(addr);
        return true;
    }

    bool load(const char *path)
    {
        handle = dlopen(path, RTLD_NOW | RTLD_LOCAL);
        if (!handle)
        {
            std::fprintf(stderr, "dlopen(%s) failed: %s\n", path, dlerror());
            return false;
        }
        return bind("kpu_fabric_create", create) && bind("kpu_fabric_due", due)
            && bind("kpu_fabric_advance", advance) && bind("kpu_fabric_read", read)
            && bind("kpu_fabric_release", release);
    }
};

KpuFabricPose makePose(int tick, double dx, double dy, double dz)
{
    static constexpr double kBase[KPU_FABRIC_MARKERS][3]{
        {0.00, 0.95, 0.00}, {0.00, 1.05, 0.00}, {0.00, 1.15, 0.00}, {0.00, 1.32, 0.00},
        {0.00, 1.48, 0.00}, {0.00, 1.66, 0.00}, {-0.08, 1.44, 0.00}, {-0.20, 1.42, 0.00},
        {-0.26, 1.14, 0.02}, {-0.28, 0.88, 0.06}, {0.08, 1.44, 0.00}, {0.20, 1.42, 0.00},
        {0.26, 1.14, 0.02}, {0.28, 0.88, 0.06}, {-0.11, 0.92, 0.00}, {-0.12, 0.50, 0.02},
        {-0.12, 0.08, 0.00}, {0.11, 0.92, 0.00}, {0.12, 0.50, 0.02}, {0.12, 0.08, 0.00},
    };
    const double t = static_cast<double>(tick) / static_cast<double>(KPU_FABRIC_HZ);
    const double sway = 0.08 * std::sin(6.283185307179586 * t);
    KpuFabricPose pose{};
    for (int i = 0; i < KPU_FABRIC_MARKERS; ++i)
    {
        pose.landmarks[i][0] = kBase[i][0] + dx + sway;
        pose.landmarks[i][1] = kBase[i][1] + dy;
        pose.landmarks[i][2] = kBase[i][2] + dz + 0.5 * t;
    }
    pose.wind[0] = 3.5 * std::sin(3.141592653589793 * t);
    pose.wind[1] = 0.0;
    pose.wind[2] = -2.0;
    pose.roll = 0.15 * std::sin(6.283185307179586 * t);
    return pose;
}

bool doublesFinite(const double *p, std::size_t n)
{
    for (std::size_t i = 0; i < n; ++i)
    {
        if (!std::isfinite(p[i])) return false;
    }
    return true;
}

bool frameFinite(const KpuFabricFrame &f)
{
    return doublesFinite(f.origin, 3) && doublesFinite(&f.basis[0][0], 9)
        && doublesFinite(&f.tubes[0][0], KPU_FABRIC_CAGES * 9)
        && doublesFinite(&f.xyz[0][0], KPU_FABRIC_NODES * 3)
        && doublesFinite(&f.directors[0][0], KPU_FABRIC_RODS * 4)
        && std::isfinite(f.stretch) && std::isfinite(f.shear)
        && std::isfinite(f.bend) && std::isfinite(f.twist);
}

bool runAtFps(const FabricApi &api, const std::vector<KpuFabricPose> &poses,
              std::uint32_t fps, KpuFabricFrame &out)
{
    KpuFabric *model = api.create(&poses[0]);
    if (!model) return false;
    std::uint64_t current = 0;
    bool ok = true;
    for (std::uint64_t frame = 1; frame <= fps; ++frame)
    {
        const int due = api.due(model, frame, fps);
        if (due < 1 || due > 8 || current + static_cast<std::uint64_t>(due) >= poses.size())
        {
            ok = false;
            break;
        }
        if (api.advance(model, poses.data() + current + 1, static_cast<std::uint32_t>(due)) != 1)
        {
            ok = false;
            break;
        }
        current += static_cast<std::uint64_t>(due);
    }
    out = {};
    ok = ok && current == KPU_FABRIC_HZ && api.read(model, &out, sizeof(out)) == 1
        && out.tick == KPU_FABRIC_HZ && frameFinite(out);
    api.release(model);
    return ok;
}

bool checkBoundaryContracts(const FabricApi &api, const std::vector<KpuFabricPose> &poses,
                            KpuFabricFrame &teleportOut)
{
    KpuFabricPose nanPose = poses[1];
    nanPose.landmarks[4][1] = std::numeric_limits<double>::quiet_NaN();
    if (api.create(&nanPose) != nullptr) return false;
    KpuFabric *model = api.create(&poses[0]);
    if (!model) return false;
    const bool stutterOk = api.due(model, 30, 60) == -1 && api.due(model, 9, 240) == -1
        && api.due(model, 8, 240) == 8 && api.advance(model, poses.data() + 1, 9) == -1;
    KpuFabricFrame before{};
    KpuFabricFrame after{};
    const bool nanOk = api.advance(model, &poses[1], 1) == 1
        && api.read(model, &before, sizeof(before)) == 1
        && api.advance(model, &nanPose, 1) == -1
        && api.read(model, &after, sizeof(after)) == 1
        && std::memcmp(&before, &after, sizeof(KpuFabricFrame)) == 0;
    const KpuFabricPose jumped = makePose(2, 50.0, 0.0, 0.0);
    teleportOut = {};
    const bool teleportOk = api.advance(model, &jumped, 1) == 1
        && api.read(model, &teleportOut, sizeof(teleportOut)) == 1
        && frameFinite(teleportOut);
    api.release(model);
    return stutterOk && nanOk && teleportOk;
}

bool runDualLibraryChecks(const char *avx2Path, const char *scalarPath)
{
    FabricApi avx2;
    FabricApi scalar;
    if (!avx2.load(avx2Path) || !scalar.load(scalarPath)) return false;
    std::vector<KpuFabricPose> poses(KPU_FABRIC_HZ + 1);
    for (int i = 0; i <= KPU_FABRIC_HZ; ++i) poses[static_cast<std::size_t>(i)] = makePose(i, 0.0, 0.0, 0.0);
    const std::array<std::uint32_t, 5> rates{240, 144, 120, 60, 30};
    KpuFabricFrame baseline{};
    bool fpsOk = true;
    for (std::uint32_t fps : rates)
    {
        KpuFabricFrame fAvx{};
        KpuFabricFrame fSca{};
        const bool ok = runAtFps(avx2, poses, fps, fAvx) && runAtFps(scalar, poses, fps, fSca)
            && std::memcmp(&fAvx, &fSca, sizeof(KpuFabricFrame)) == 0;
        if (fps == 240) baseline = fAvx;
        const bool matchBase = ok && std::memcmp(&fAvx, &baseline, sizeof(KpuFabricFrame)) == 0;
        std::printf("[%s] fabric_fps_%u_avx2_vs_scalar_and_cross_fps\n", matchBase ? "PASS" : "FAIL", fps);
        fpsOk = fpsOk && matchBase;
    }
    KpuFabricFrame tpAvx{};
    KpuFabricFrame tpSca{};
    const bool contractOk = checkBoundaryContracts(avx2, poses, tpAvx)
        && checkBoundaryContracts(scalar, poses, tpSca)
        && std::memcmp(&tpAvx, &tpSca, sizeof(KpuFabricFrame)) == 0;
    std::printf("[%s] fabric_500ms_stutter_50m_teleport_nan_reject\n", contractOk ? "PASS" : "FAIL");
    return fpsOk && contractOk;
}
} // namespace

int main(int argc, char **argv)
{
    if (argc != 1 && argc != 3)
    {
        std::fprintf(stderr, "Usage: %s [<avx2_libkritika_physics_next.so> <scalar_libkritika_physics_next.so>]\n", argv[0]);
        return 2;
    }
    std::uint64_t hash = kFnvOffset;
    const bool guardsOk = runNumericGuards(hash);
    std::printf("FNV1A_HASH=0x%016llx\n", static_cast<unsigned long long>(hash));
    if (!guardsOk) return 1;
    if (argc == 3 && !runDualLibraryChecks(argv[1], argv[2])) return 1;
    return 0;
}
