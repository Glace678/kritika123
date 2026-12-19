// 【模块职责】定义独立、显式启用的原创场景碰撞接口。
// 【上游入口与下游输出】只读箱体/骨链/控制段，返回真实接触和世界空间碎片。
// 【线程模型与不变量】每次调用独立；同批次不可逆碎裂，失败不写输出。
// 【安全修改指南】不接受网络数据或资源路径；旧房间与导出表完全不受影响。
#pragma once
#include <stdint.h>

#ifdef __cplusplus
extern "C"
{
#include "kpu_authored_scene_layout.h"
}
#else
#include "kpu_authored_scene_layout.h"
#endif
