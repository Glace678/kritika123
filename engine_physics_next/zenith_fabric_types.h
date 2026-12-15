// 【模块职责】定义可移植的布料、发束和服饰垂带状态交换格式。
// 【上游入口与下游输出】姿态驱动独立角色和原生房间中的同一求解器；可读帧保留世界点与共旋参考系。
// 【线程模型与不变量】骨骼坐标和标定均以米为单位。旋转为 w,x,y,z，帧长固定为 1/240 秒。
// 【安全修改指南（供人类与轻量 AI 阅读）】变更数目必须同步绑定、渲染、历史记录和独立的所有顶点净空复核。
#pragma once
#include <stdint.h>

enum
{
    KPU_FABRIC_MARKERS = 20,
    KPU_FABRIC_CAGES = 14,
    KPU_FABRIC_PANEL = 120,
    KPU_FABRIC_NODES = 168,
    KPU_FABRIC_RODS = 42,
    KPU_FABRIC_HZ = 240
};

typedef struct KpuFabricPose
{
    double landmarks[KPU_FABRIC_MARKERS][3];
    double wind[3];
    double roll;
} KpuFabricPose;

typedef struct KpuFabricFrame
{
    uint64_t tick;
    uint64_t corrections;
    uint64_t anchor_adjustments;
    uint64_t recoveries;
    double origin[3];
    double basis[3][3];
    double tubes[KPU_FABRIC_CAGES][9];
    double xyz[KPU_FABRIC_NODES][3];
    double directors[KPU_FABRIC_RODS][4];
    double stretch;
    double shear;
    double bend;
    double twist;
} KpuFabricFrame;
