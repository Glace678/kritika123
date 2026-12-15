// 【模块职责】向本地客户端暴露带范围检查的无状态双精度物理步进。
// 【上游入口与下游输出】调用者给出当前接触速度和累计冲量；输出使用房间同款 De Saxcé 投影。
// 【线程模型与不变量】调用线程自带状态，拒绝非有限值和超范围输入，失败不改调用方数组。
// 【安全修改指南（供人类与轻量 AI 阅读）】变更范围或单位后运行 tools/zenith_physics_tests/verify.py。
#include "zenith_bridge.h"
#include "../zenith/physics/contact.hpp"
#include "../zenith/physics/rotation.hpp"
#include "../zenith/physics/shallow_water.hpp"
#include "../zenith/physics/wading_force.hpp"

namespace
{
bool bounded(const double *values, int count, double maxMagnitude)
{
    if (!values)
    {
        return false;
    }
    for (int index = 0; index < count; ++index)
    {
        if (!std::isfinite(values[index]) || std::abs(values[index]) > maxMagnitude)
        {
            return false;
        }
    }
    return true;
}
} // namespace

// 速度 velocity [m/s]，步长质量 stepMass [kg]，摩擦系数 friction [1]，累计冲量 impulse [N·s]。
extern "C" int kpu_contact_step(const double *velocity, double stepMass, double friction, double *impulse)
{
    if (!bounded(velocity, 3, 1.e12) || !bounded(impulse, 3, 1.e25))
    {
        return 0;
    }
    if (!(stepMass > 0 && stepMass <= 1.e12 && friction > 0 && friction <= 1.e4))
    {
        return 0;
    }
    using namespace zenith::physics;
    const ContactVector speed{velocity[0], velocity[1], velocity[2]};
    const ContactVector old{impulse[0], impulse[1], impulse[2]};
    const auto result = contactSweep(speed, old, stepMass, friction);
    impulse[0] = result.normal;
    impulse[1] = result.across;
    impulse[2] = result.along;
    return 1;
}

// 主惯量 principal [kg·m²]，体角动量 body momentum [kg·m²/s]，时间 seconds [s]。
extern "C" int kpu_rotation_step(double *state, const double *principal, double seconds)
{
    if (!bounded(state, 7, 1.e12) || !bounded(principal, 3, 1.e12))
    {
        return 0;
    }
    using namespace zenith::physics;
    const Rotation initial{state[0], {state[1], state[2], state[3]}};
    Spin body{initial, {state[4], state[5], state[6]}};
    if (!body.advance({principal[0], principal[1], principal[2]}, seconds))
    {
        return 0;
    }
    state[0] = body.attitude.scalar;
    state[1] = body.attitude.axis.x;
    state[2] = body.attitude.axis.y;
    state[3] = body.attitude.axis.z;
    state[4] = body.momentum.x;
    state[5] = body.momentum.y;
    state[6] = body.momentum.z;
    return 1;
}

// 两块存储区均由调用者管理。在工作区求解，全部子步成功后才覆盖原网格。
static bool waterInputs(KpuWaterCell *grid, uint32_t width, uint32_t height, KpuWaterCell *scratch,
                        uint32_t capacity, const uint8_t *present)
{
    if (!grid || !scratch || width < 2 || height < 2)
    {
        return false;
    }
    if (width > zenith::water::maxSize || height > zenith::water::maxSize || capacity < width * height)
    {
        return false;
    }
    const auto first = reinterpret_cast<uintptr_t>(grid);
    const auto second = reinterpret_cast<uintptr_t>(scratch);
    const auto separation = first > second ? first - second : second - first;
    if (separation < sizeof(KpuWaterCell) * width * height)
    {
        return false;
    }
    if (present)
    {
        const auto start = reinterpret_cast<uintptr_t>(present);
        const auto extent = sizeof(KpuWaterCell) * width * height;
        for (auto origin : {first, second})
        {
            if (start < origin ? origin - start < width * height : start - origin < extent)
            {
                return false;
            }
        }
        uint32_t used = 0;
        for (uint32_t i = 0; i < width * height; ++i)
        {
            if (present[i] > 1)
            {
                return false;
            }
            used += present[i];
        }
        if (!used)
        {
            return false;
        }
    }
    return true;
}

static int waterStep(KpuWaterCell *grid, uint32_t width, uint32_t height, double spacing, double seconds,
                     KpuWaterCell *scratch, uint32_t capacity, const uint8_t *present)
{
    if (!waterInputs(grid, width, height, scratch, capacity, present))
    {
        return 0;
    }
    std::copy_n(grid, width * height, scratch);
    if (!zenith::water::advance(scratch, width, height, spacing, seconds, present))
    {
        return 0;
    }
    std::copy_n(scratch, width * height, grid);
    return 1;
}

extern "C" int kpu_water_step(KpuWaterCell *grid, uint32_t width, uint32_t height, double spacing,
                              double seconds, KpuWaterCell *scratch, uint32_t capacity)
{
    return waterStep(grid, width, height, spacing, seconds, scratch, capacity, nullptr);
}

extern "C" int kpu_water_region(KpuWaterCell *grid, uint32_t width, uint32_t height, double spacing,
                                double seconds, KpuWaterCell *scratch, uint32_t capacity, const uint8_t *present)
{
    if (!present)
    {
        return 0;
    }
    return waterStep(grid, width, height, spacing, seconds, scratch, capacity, present);
}

extern "C" const KpuPhysicsV1 *kpu_register_v1(uint32_t abi, uint32_t bytes)
{
    static const KpuPhysicsV1 table{1, sizeof(KpuPhysicsV1), kpu_contact_step, kpu_rotation_step, kpu_water_step};
    if (abi != table.abi || bytes != table.bytes)
    {
        return nullptr;
    }
    return &table;
}

extern "C" uint32_t kpu_water_lanes(void)
{
    return zenith::water::denseLanes();
}

namespace
{
struct Buffer
{
    const void *address;
    size_t length;

    bool touches(Buffer other) const
    {
        const auto a = reinterpret_cast<uintptr_t>(address);
        const auto b = reinterpret_cast<uintptr_t>(other.address);
        return a < b ? b - a < length : a - b < other.length;
    }
};
} // namespace

extern "C" int kpu_water_stride(KpuWaterCell *grid, uint32_t width, uint32_t height,
                                double spacing, double seconds, KpuWaterCell *scratch, uint32_t capacity,
                                const uint8_t *present, const KpuFootPath *paths, uint32_t count,
                                KpuFootExchange *results, uint32_t bytes)
{
    namespace swim = zenith::water::wading;
    if (!present || !paths || !results || !count || count > swim::limit || bytes < sizeof(*results) * count)
    {
        return 0;
    }
    if (!waterInputs(grid, width, height, scratch, capacity, present))
    {
        return 0;
    }
    const size_t cells = width * height;
    const Buffer input{paths, sizeof(*paths) * count};
    const Buffer output{results, sizeof(*results) * count};
    const Buffer stores[] = {
        {grid, sizeof(*grid) * cells}, {scratch, sizeof(*scratch) * cells}, {present, cells},
    };
    if (input.touches(output))
    {
        return 0;
    }
    for (auto buffer : stores)
    {
        if (buffer.touches(input) || buffer.touches(output))
        {
            return 0;
        }
    }
    std::copy_n(grid, cells, scratch);
    KpuFootExchange temporary[swim::limit]{};
    swim::Layer lake{scratch, present, int(width), int(height), spacing, seconds};
    if (!swim::drive(lake, paths, count, temporary))
    {
        return 0;
    }
    std::copy_n(scratch, cells, grid);
    std::copy_n(temporary, count, results);
    return 1;
}
