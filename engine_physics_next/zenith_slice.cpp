// 【模块职责】对调用方给出的局部场景网格执行受容量与拓扑检查的平面切割。
// 【上游入口与下游输出】kpu_mesh_slice 返回独占句柄；只读两侧视图在 kpu_mesh_release 前有效。
// 【线程模型与不变量】所有中间计算先在私有副本完成；不在既有刚体帧内隐式分配或更改原始网格。
// 【安全修改指南（供人类与轻量 AI 阅读）】不得绕过网格闭合或体积核验。调用方按错误码跳过无效切面。
#include "section_private.hpp"
#include "../zenith/physics/mesh_slice.hpp"
#include <memory>

struct KpuSlice
{
    zenith::mesh::Output geometry;
};

int kzs_impl::closed(const KpuSurfaceVertex *vertices, uint32_t count, const KpuSurfaceFace *faces,
                     uint32_t triangles, const double *plane, KpuSlice **result, bool consistent_section)
{
    if (!vertices || !faces || !plane || !result || count < 4 || count > 65535)
    {
        return 0;
    }
    if (triangles < 4 || triangles > 131072)
    {
        return 0;
    }
    try
    {
        auto handle = std::make_unique<KpuSlice>();
        zenith::mesh::Cutter cutter(handle->geometry, consistent_section);
        const int status = cutter.cut({vertices, count}, {faces, triangles}, plane);
        if (status == 1)
        {
            *result = handle.release();
        }
        return status;
    }
    catch (const std::bad_alloc &)
    {
        return -5;
    }
}

extern "C" int kpu_mesh_slice(const KpuSurfaceVertex *v, uint32_t n, const KpuSurfaceFace *f,
                              uint32_t m, const double *p, KpuSlice **h)
{
    return kzs_impl::closed(v, n, f, m, p, h, false);
}

extern "C" int kpu_mesh_part(const KpuSlice *handle, uint32_t side, KpuSliceView *view, uint32_t bytes)
{
    if (!handle || side > 1 || !view || bytes != sizeof(*view))
    {
        return 0;
    }
    *view = handle->geometry.view(side);
    return 1;
}

extern "C" void kpu_mesh_release(KpuSlice *handle)
{
    delete handle;
}
