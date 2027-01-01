// 逐帧检查同一份角色姿态经两个原生衣物库后的输出。两份库由调用者明确指定。
#pragma once
#include "zenith_bridge.h"
#include <array>
#include <bit>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <filesystem>
#include <limits>
#include <system_error>
#include <vector>
#ifdef _WIN32
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#include <shellapi.h>
#else
#include <dlfcn.h>
#endif

namespace l160_fabric
{
namespace
{
struct FabricApi
{
#ifdef _WIN32
    HMODULE handle{};
#else
    void *handle{};
#endif
    KpuFabric *(*create)(const KpuFabricPose *) = nullptr;
    int (*due)(const KpuFabric *, std::uint64_t, std::uint32_t) = nullptr;
    int (*advance)(KpuFabric *, const KpuFabricPose *, std::uint32_t) = nullptr;
    int (*read)(const KpuFabric *, KpuFabricFrame *, std::uint32_t) = nullptr;
    void (*release)(KpuFabric *) = nullptr;

    FabricApi() = default;
    FabricApi(const FabricApi &) = delete;
    FabricApi &operator=(const FabricApi &) = delete;
    ~FabricApi()
    {
        if (!handle) return;
#ifdef _WIN32
        FreeLibrary(handle);
#else
        dlclose(handle);
#endif
    }

    template<class Fn> bool bind(const char *name, Fn &target)
    {
#ifdef _WIN32
        const auto symbol = GetProcAddress(handle, name);
#else
        const auto symbol = dlsym(handle, name);
#endif
        if (!symbol)
        {
            std::fprintf(stderr, "Cloth module does not export %s\n", name);
            return false;
        }
        target = std::bit_cast<Fn>(symbol);
        return true;
    }

    bool load(const std::filesystem::path &path)
    {
        std::error_code error;
        const auto absolute = std::filesystem::absolute(path, error);
        if (error) return false;
#ifdef _WIN32
        handle = LoadLibraryExW(absolute.c_str(), nullptr,
                                LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR | LOAD_LIBRARY_SEARCH_SYSTEM32);
        if (!handle) std::fprintf(stderr, "Cannot load cloth DLL (Windows error %lu)\n", GetLastError());
#else
        handle = dlopen(absolute.c_str(), RTLD_NOW | RTLD_LOCAL);
        if (!handle) std::fprintf(stderr, "Cannot load cloth module: %s\n", dlerror());
#endif
        return handle && bind("kpu_fabric_create", create) && bind("kpu_fabric_due", due)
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

bool runDualLibraryChecks(const std::filesystem::path &avx2Path, const std::filesystem::path &scalarPath)
{
    std::error_code error;
    if (std::filesystem::equivalent(avx2Path, scalarPath, error) || error)
    {
        std::fprintf(stderr, "Select two different existing cloth modules.\n");
        return false;
    }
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

inline bool check([[maybe_unused]] char **argv)
{
#ifdef _WIN32
    // Narrow main() arguments can lose characters in a Windows workspace path.
    int count = 0;
    auto *wide = CommandLineToArgvW(GetCommandLineW(), &count);
    if (!wide) return false;
    const bool ok = count == 4 && runDualLibraryChecks(wide[2], wide[3]);
    LocalFree(wide);
    return ok;
#else
    return runDualLibraryChecks(argv[2], argv[3]);
#endif
}
} // namespace l160_fabric
