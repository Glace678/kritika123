// 【模块职责】定义以世界标记和朝向驱动的自有虚拟骨架、关节扰动与惯性回正状态。
// 【上游入口与下游输出】姿态宿主提供当前标记、世界旋转和角扰动；结果直接作为服饰或镜头的身体观测点。
// 【线程模型与不变量】统一米、千克、秒和弧度，四元数 wxyz，角冲量为世界轴，角速度和偏差在父关节系。
// 【安全修改指南（供人类与轻量 AI 阅读）】这是对角等效惯量的动画层；不应当作全身耦合动力学或碰撞裁决。
#pragma once
#include "zenith_fabric_types.h"

typedef struct KpuRigConfig
{
    double inertia[KPU_FABRIC_MARKERS];
    double angular_rate;
    double damping_ratio;
} KpuRigConfig;

typedef struct KpuRigPose
{
    KpuFabricPose source;
    double wxyz[KPU_FABRIC_MARKERS][4];
    double impulse[KPU_FABRIC_MARKERS][3];
} KpuRigPose;

typedef struct KpuRigFrame
{
    uint64_t tick;
    KpuFabricPose driven;
    double wxyz[KPU_FABRIC_MARKERS][4];
    double offset[KPU_FABRIC_MARKERS][4];
    double relative[KPU_FABRIC_MARKERS][3];
    double world_torque[KPU_FABRIC_MARKERS][3];
    double applied[KPU_FABRIC_MARKERS][3];
    double energy[KPU_FABRIC_MARKERS];
} KpuRigFrame;
