// 【模块职责】定义角色足底线段与单层浅水格的交换契约，供宿主接回水平冲量与水面显示信息。
// 【上游入口与下游输出】输入局部米制足底路径、半径和质量，输出本步湿润时间、反冲量与喷溅采样。
// 【线程模型与不变量】宿主单线程独占水层。同帧按传入次序处理；调用返回后不保留指针。
// 【安全修改指南（供人类与轻量 AI 阅读）】竖直挤水是外部做功，不能误记成三维封闭动量守恒。
#pragma once
#include <stdint.h>

typedef struct KpuFootPath
{
    double start[3];
    double finish[3];
    double radius;
    double mass;
} KpuFootPath;

typedef struct KpuFootExchange
{
    double wet_seconds;
    double covered_seconds;
    double water_impulse[2];
    double body_impulse[2];
    double drag_loss;
    double vertical_budget;
    double radial_work;
    double probe[3];
    double normal[3];
    double depth;
    double weber;
    double froude;
    uint32_t contacts;
    uint32_t spray;
} KpuFootExchange;
