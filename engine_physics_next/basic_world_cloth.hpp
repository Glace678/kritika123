// 【模块职责】推进旧代房间的布料与头发，固定 512 顶点网格不再为约束列表单独扩容。
// 【上游入口与下游输出】kp_world 建房时设定拓扑，kp_step 推进，kp_snapshot 导出粒子。
// 【线程模型与不变量】每房间单写；四次约束迭代及边的顺序决定既有回放的浮点位。
// 【安全修改指南（供人类与轻量 AI 阅读）】变动拓扑后复核每种连边数量、make check 与九份回放。
#pragma once
#include "rigid.hpp"
#include <array>
#include <numbers>
#include <stdexcept>

namespace basic_world
{
struct Link
{
    int first, second;
    float rest, alpha, lambda;
};
struct Cloth
{
    static constexpr int cols = 32, vertices = KP_CLOTH;
    static constexpr float dt = body::step;
    static_assert(vertices >= 2 * cols && vertices % cols == 0);
    // Each row has a horizontal ring. Adjacent rows add three edges per
    // node; a second previous row adds one bend edge per node.
    static constexpr int linkCount = vertices + 3 * (vertices - cols) + vertices - 2 * cols;
    V p[vertices]{}, old[vertices]{};
    std::array<Link, linkCount> links;
    std::array<V, 24> hair{}, last{};
    Cloth()
    {
        std::size_t written = 0;
        auto link = [&](int first, int second, float compliance) {
            links.at(written++) = {first, second, std::sqrt(mag2(p[first] - p[second])),
                                   compliance / (dt * dt), 0};
        };
        for (int i = 0; i < vertices; ++i)
        {
            int x = i % cols, y = i / cols;
            float t = x * (2.f * std::numbers::pi_v<float> / cols), r = .285f + y * .019f;
            p[i] = old[i] = {r * std::cos(t), 1.22f - y * .051f, r * std::sin(t)};
        }
        for (int i = 0; i < vertices; ++i)
        {
            int right = i / cols * cols + (i + 1) % cols;
            link(i, right, 1.e-6f);
            if (i >= cols)
            {
                link(i, i - cols, 1.e-7f);
                link(i, right - cols, 5.e-6f);
                link(i - cols, right, 5.e-6f);
            }
            if (i >= 2 * cols)
            {
                link(i, i - 2 * cols, 1.e-4f);
            }
        }
        if (written != links.size())
        {
            throw std::logic_error("incomplete cloth topology");
        }
        for (int i = 0; i < 24; ++i)
        {
            last[i] = hair[i] = V{0, 1.8f - i * .039f, -.3f};
        }
    }
    static void project(V &q, float radius)
    {
        V axis{0, std::clamp(q.y, .33f, 1.46f), 0};
        V diff = q - axis;
        if (mag2(diff) < radius * radius)
        {
            q = axis + (mag2(diff) > 1.e-16f ? unit(diff) : along(0)) * radius;
        }
    }
    void integrate(uint32_t frame)
    {
        float t = frame * dt, wind = 5.3f * std::sin(4 * t), swing = std::sin(7 * t);
        // A short tangential acceleration models a fast slash; only the belt is kinematic.
        for (int i = cols; i < vertices; ++i)
        {
            V now = p[i], a{wind, -9.81f, 1.65f};
            if (frame % 120 < 16)
            {
                a += V{-now.z, 0, now.x} * (swing * 85.f);
            }

            p[i] += (now - old[i]) * .988f + a * (dt * dt);
            old[i] = now;
        }
        for (int i = 1; i < 24; ++i)
        {
            V q = hair[i];
            hair[i] += (q - last[i]) * .98f + V{wind + swing * 6, -9.81f, 0} * (dt * dt);
            last[i] = q;
        }
    }

    void solveLinks()
    {
        for (auto &link : links)
        {
            if (link.first < cols && link.second < cols)
            {
                continue;
            }

            V d = p[link.first] - p[link.second];
            float length = std::sqrt(std::max(1.e-14f, mag2(d)));
            float firstWeight = link.first >= cols, secondWeight = link.second >= cols;
            float dl = (-length + link.rest - link.alpha * link.lambda)
                / (firstWeight + secondWeight + link.alpha);
            link.lambda += dl;
            V change = d * (dl / length);
            p[link.first] += change * firstWeight;
            p[link.second] -= change * secondWeight;
        }
    }

    void projectBodyAndHair()
    {
        for (int i = cols; i < vertices; ++i)
        {
            project(p[i], .251f);
        }

        for (int i = 1; i < 24; ++i)
        {
            hair[i] = hair[i - 1] + unit(hair[i] - hair[i - 1]) * .039f;
            project(hair[i], .27f);
        }
    }

    void step(uint32_t frame)
    {
        integrate(frame);
        for (auto &link : links)
        {
            link.lambda = 0;
        }
        for (int pass = 0; pass < 4; ++pass)
        {
            solveLinks();
            projectBodyAndHair();
        }
    }
};
} // namespace basic_world
