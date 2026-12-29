// 【模块职责】为自有刚体房间构建精确表面积划分的层次包围盒，并重装碰撞候选。
// 【上游入口与下游输出】Rigid 初始化时构建；每个物理步 refit 后以确定性顺序枚举相交对。
// 【线程模型与不变量】房间独占节点和顺序；一次建树共用一个临时后缀数组，递归返回时不保留它。
// 【安全修改指南（供人类与轻量 AI 阅读）】不能改变相等代价或边界的顺序；以同种子比对节点、300 帧快照和标量/SIMD。
#pragma once
#include "kritika_phys_next.h"
#include "math3.hpp"
#include <algorithm>
#include <array>
#include <limits>
#include <vector>

namespace body
{
constexpr int B = KP_BODY_COUNT;
struct Box
{
    V lo, hi;
    float area() const
    {
        V e = hi - lo;
        return e.x * e.y + e.y * e.z + e.z * e.x;
    }
    Box join(Box b) const
    {
        return {low(lo, b.lo), high(hi, b.hi)};
    }
    bool meets(Box b) const
    {
        return lo.x <= b.hi.x && lo.y <= b.hi.y && lo.z <= b.hi.z && hi.x >= b.lo.x && hi.y >= b.lo.y &&
               hi.z >= b.lo.z;
    }
};
struct Node
{
    Box box;
    int left = -1, right = -1, start = 0, end = 0;
};
struct Accel
{
    std::array<Box, B> boxes{};
    std::array<int, B> order{};
    std::vector<Node> nodes;
    int build(int start, int end)
    {
        // 根节点之后只复用这一个临时数组；选择完切分后，父节点不再读它。
        std::vector<Box> suffix;
        if (end - start > 4)
        {
            suffix.resize(end - start);
        }
        // A sorted winning permutation is reused by child calls only after its
        // parent has consumed it. This fixed scratch adds no heap allocation.
        std::array<int, B> winningOrder;
        return buildRange(start, end, suffix, winningOrder);
    }

private:
    void sortAxis(int start, int end, int axis)
    {
        std::sort(order.begin() + start, order.begin() + end, [&](int left, int right) {
            const float leftEdge = boxes[left].lo.axis(axis);
            const float rightEdge = boxes[right].lo.axis(axis);
            return leftEdge == rightEdge ? left < right : leftEdge < rightEdge;
        });
    }

    int chooseCut(int start, int end, std::vector<Box> &suffix, std::array<int, B> &winningOrder)
    {
        int bestAxis = 0, cut = (start + end) / 2;
        float best = std::numeric_limits<float>::max();
        for (int axis = 0; axis < 3; ++axis)
        {
            sortAxis(start, end, axis);
            Box tail = boxes[order[end - 1]];
            suffix[end - 1 - start] = tail;
            for (int i = end - 2; i > start; --i)
            {
                suffix[i - start] = tail = tail.join(boxes[order[i]]);
            }

            Box head = boxes[order[start]];
            for (int i = start + 1; i < end; ++i)
            {
                if (i > start + 1) {
                    head = head.join(boxes[order[i - 1]]);
                }
                float score = (i - start) * head.area() + (end - i) * suffix[i - start].area();
                if (score < best)
                {
                    bestAxis = axis;
                    cut = i;
                    best = score;
                }
            }
            if (bestAxis == axis && axis != 2) {
                std::copy(order.begin() + start, order.begin() + end, winningOrder.begin() + start);
            }
        }
        // The third axis is already sorted. Earlier winners retain the exact
        // original total ordering, including equal lower edges and tie IDs.
        if (bestAxis != 2) {
            std::copy(winningOrder.begin() + start, winningOrder.begin() + end, order.begin() + start);
        }
        return cut;
    }

    int buildRange(int start, int end, std::vector<Box> &suffix, std::array<int, B> &winningOrder)
    {
        int index = static_cast<int>(nodes.size());
        Box whole = boxes[order[start]];
        for (int j = start + 1; j < end; ++j)
        {
            whole = whole.join(boxes[order[j]]);
        }

        nodes.push_back({whole, -1, -1, start, end});
        if (end - start <= 4)
        {
            return index;
        }

        const int cut = chooseCut(start, end, suffix, winningOrder);
        const int left = buildRange(start, cut, suffix, winningOrder);
        const int right = buildRange(cut, end, suffix, winningOrder);
        nodes[index].left = left;
        nodes[index].right = right;
        return index;
    }

public:
    void refit()
    {
        for (auto it = nodes.rbegin(); it != nodes.rend(); ++it)
        {
            Node &n = *it;
            if (n.left >= 0)
            {
                n.box = nodes[n.left].box.join(nodes[n.right].box);
            }

            else
            {
                n.box = boxes[order[n.start]];
                for (int i = n.start + 1; i < n.end; ++i)
                {
                    n.box = n.box.join(boxes[order[i]]);
                }
            }
        }
    }
    template <class F> void pairs(int first, int second, F &visit) const
    {
        const Node &a = nodes[first];
        const Node &b = nodes[second];
        if (!a.box.meets(b.box))
        {
            return;
        }
        if (first == second && a.left >= 0)
        {
            pairs(a.left, a.left, visit);
            pairs(a.left, a.right, visit);
            pairs(a.right, a.right, visit);
            return;
        }
        if (a.left >= 0 && (b.left < 0 || a.end - a.start > b.end - b.start))
        {
            pairs(a.left, second, visit);
            pairs(a.right, second, visit);
            return;
        }
        if (b.left >= 0)
        {
            pairs(first, b.left, visit);
            pairs(first, b.right, visit);
            return;
        }
        visitLeafPairs(a, b, first == second, visit);
    }

    template <class F> void visitLeafPairs(const Node &a, const Node &b, bool same, F &visit) const
    {
        for (int i = a.start; i < a.end; ++i)
        {
            for (int j = same ? i + 1 : b.start; j < b.end; ++j)
            {
                if (boxes[order[i]].meets(boxes[order[j]]))
                {
                    visit(order[i], order[j]);
                }
            }
        }
    }
};
} // namespace body
