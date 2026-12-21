// v1/v2 共用所有权和有向半边检查，不把策略位加入公开调用布局。
#pragma once
#include "zenith_bridge.h"
namespace kzs_impl {
int closed(const KpuSurfaceVertex *, uint32_t, const KpuSurfaceFace *, uint32_t,
           const double *, KpuSlice **, bool consistent_section);
}
