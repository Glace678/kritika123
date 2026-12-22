// 【模块职责】生成可继续裁切的闭合网格与按需的表面细节。
// 【上游入口与下游输出】调用已有有向半边及耳切实现，返回公开的第二版结果。
// 【线程模型与不变量】主调用只出几何；昂贵细节由需要的调用方索取。
// 【安全修改指南（供人类与轻量 AI 阅读）】验证两半体都能继续剖切并保持外皮纹理坐标。
// 接现有闭合半边/带孔耳切器。v2 正常返回的两份半体可继续作为后续平面输入。
// 主调用只生成网格；惯量和盖面角 UV 是可选的按需读取，不把展示成本压进旧 ABI。
#include "section_private.hpp"
#include "surface_moments.hpp"
extern "C" int kzs_slice_mesh_v2(const KpuSurfaceVertex *v, uint32_t n,
                                 const KpuSurfaceFace *f, uint32_t m,
                                 const double *p, KpuSlice **out) {
  if (!out) {
    return 0;
  }
  *out = nullptr;
  return kzs_impl::closed(v, n, f, m, p, out, true);
}
extern "C" int kzs_surface_details_v2(const KpuSlice *h, uint32_t side,
                                      KzsSurfaceDetails *r, uint32_t bytes) {
  if (!r || bytes != sizeof(*r)) {
    return 0;
  }
  KpuSliceView v{};
  if (!kpu_mesh_part(h, side, &v, sizeof(v)) || v.cap_begin >= v.triangle_count) {
    return 0;
  }
  KzsSurfaceDetails tmp{};
  if (!kzs::details(v, tmp)) {
    return 0;
  }
  *r = tmp;
  return 1;
}
extern "C" int kzs_cap_uv_v2(const KpuSlice *h, uint32_t side,
                             const KzsSurfaceDetails *r, double *uv,
                             uint32_t count) {
  if (!r || !uv) {
    return 0;
  }
  KpuSliceView v{};
  if (!kpu_mesh_part(h, side, &v, sizeof(v)) || v.cap_begin >= v.triangle_count) {
    return 0;
  }
  if (count < 6u * (v.triangle_count - v.cap_begin)) {
    return 0;
  }
  const double w = r->uv_max[0] - r->uv_min[0], t = r->uv_max[1] - r->uv_min[1];
  if (!std::isfinite(w) || !std::isfinite(t) || w <= 0 || t <= 0) {
    return 0;
  }
  kzs::CapFrame frame(v);
  for (uint32_t i = v.cap_begin; i < v.triangle_count; i++) {
    for (const auto id : v.triangles[i].v) {
      const auto p = frame.at(v.vertices[id].xyz);
      *uv++ = (p[0] - r->uv_min[0]) / w;
      *uv++ = (p[1] - r->uv_min[1]) / t;
    }
  }
  return 1;
}
