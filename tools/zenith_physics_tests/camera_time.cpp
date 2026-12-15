// 【模块职责】为独立有理数检验暴露镜头实际使用的时长决策，不向客户端库新增任何 ABI。
// 【上游入口与下游输出】camera_time.py 传入原始双精度值，读取闭区间解或不合格状态。
// 【线程模型与不变量】无共享状态，逐个检验原值和相邻值。
// 【安全修改指南（供人类与轻量 AI 阅读）】不要将本测试入口写入 Windows 导出清单。
#include "native_runtime_bridge/camera_director/shot_duration.hpp"

extern "C" double checked_seconds(double requested, double jerk)
{
    return zenith::cinema::duration::minimum(requested, jerk);
}
