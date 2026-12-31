// 【模块职责】验证 cap_loops.hpp 的最右点降序桥接、共锚点内角扇区选点与契约化环上限。
// 【上游入口与下游输出】独立编译运行，覆盖双孔遮挡双向排序、共锚点双向/三孔排序及 4096 边棱柱切片。
// 【线程模型与不变量】无共享可变状态；每组合法闭合网格切片必须返回 rc = 1 且双侧体积守恒误差 < 1e-9。
// 【安全修改指南（供人类与轻量 AI 阅读）】禁止放宽体积容差或删减逆序对照；修改桥接谓词后须全量重跑本测试。
#include "mesh_slice.hpp"
#include <algorithm>
#include <cmath>
#include <iostream>
#include <numbers>
#include <stdexcept>
#include <string>
#include <vector>

namespace
{
using namespace zenith::mesh;

void require(bool condition, const std::string &message)
{
    if (!condition)
    {
        throw std::runtime_error(message);
    }
}

struct Mesh2D
{
    std::vector<Flat> points;
    std::vector<Triangle> capTris;
    std::vector<Loop> loops;
};

struct Solid
{
    std::vector<Vertex> vertices;
    std::vector<Face> faces;
};

Vertex makeVertex(double x, double y, double z)
{
    Vertex v{};
    v.xyz[0] = x;
    v.xyz[1] = y;
    v.xyz[2] = z;
    v.normal[2] = z >= 0 ? 1.0 : -1.0;
    v.tangent[0] = 1.0;
    v.uv[0] = x * 0.1;
    v.uv[1] = y * 0.1;
    return v;
}

Solid extrude(const Mesh2D &shape, const std::vector<Index> &loopOrder)
{
    Solid solid;
    const auto n = static_cast<Index>(shape.points.size());
    solid.vertices.reserve(2 * n);
    for (const auto &p : shape.points)
    {
        solid.vertices.push_back(makeVertex(p.u, p.v, -1.0));
    }
    for (const auto &p : shape.points)
    {
        solid.vertices.push_back(makeVertex(p.u, p.v, 1.0));
    }
    for (Index li : loopOrder)
    {
        const auto &loop = shape.loops[li];
        const auto m = static_cast<Index>(loop.size());
        for (Index i = 0; i < m; ++i)
        {
            const Index a = loop[i];
            const Index b = loop[(i + 1) % m];
            solid.faces.push_back({{a, b, n + b}});
            solid.faces.push_back({{a, n + b, n + a}});
        }
    }
    for (const auto &tri : shape.capTris)
    {
        solid.faces.push_back({{tri[0], tri[2], tri[1]}});
        solid.faces.push_back({{n + tri[0], n + tri[1], n + tri[2]}});
    }
    return solid;
}

void assertSlice(const Solid &solid, Index expectedHoles, const std::string &label)
{
    const double plane[4]{0.0, 0.0, 1.0, 0.0};
    for (bool v2 : {false, true})
    {
        Output out;
        Cutter cutter(out, v2);
        const int rc = cutter.cut(solid.vertices, solid.faces, plane);
        require(rc == 1, label + (v2 ? " (v2)" : " (v1)") + " rc=" + std::to_string(rc));
        require(out.holes == expectedHoles, label + " hole count mismatch");
        const double total = out.sides[0].volume + out.sides[1].volume;
        const double absErr = std::abs(total - out.original);
        const double relErr = absErr / out.original;
        require(absErr < 1.e-9 && relErr < 1.e-9, label + " volume drift");
    }
}

Mesh2D buildOccludedDualHole()
{
    // Outer rectangle [-10,10]x[-4,4] (CCW), H1 (left nose at (-1,0)), H2 (right wall [1,3]x[-3,3]).
    // H1's rightmost vertex (-1,0) is occluded from all 4 outer corners by H1 itself and H2.
    Mesh2D m;
    m.points = {
        {-10, -4}, {10, -4}, {10, 4}, {-10, 4},
        {-6, 0}, {-4, 3}, {-1, 0}, {-4, -3},
        {1, -3}, {1, 3}, {3, 3}, {3, -3},
    };
    m.loops = {
        {0, 1, 2, 3},
        {4, 5, 6, 7},
        {8, 9, 10, 11},
    };
    // Exact CCW triangulation of outer minus H1 and H2.
    m.capTris = {
        {0, 7, 4}, {0, 4, 3}, {3, 4, 5},
        {0, 1, 8}, {0, 8, 7}, {7, 8, 6}, {6, 8, 9}, {6, 9, 5}, {5, 9, 3}, {3, 9, 2},
        {1, 11, 8}, {1, 2, 10}, {1, 10, 11}, {2, 9, 10},
    };
    return m;
}

void testOccludedDualHoles()
{
    const Mesh2D shape = buildOccludedDualHole();
    // Loop 0 = outer, Loop 1 = H1 (left, u=-1), Loop 2 = H2 (right, u=3).
    assertSlice(extrude(shape, {0, 1, 2}), 2, "TEST2_H1_H2");
    assertSlice(extrude(shape, {0, 2, 1}), 2, "TEST2_H2_H1");
    assertSlice(extrude(shape, {1, 2, 0}), 2, "TEST2_H1_H2_O");
    assertSlice(extrude(shape, {2, 1, 0}), 2, "TEST2_H2_H1_O");
}

Mesh2D buildSharedAnchorTwoHoles(double upperRightU, double lowerRightU)
{
    // Outer polygon with reflex notch V = (0,0) (index 3).
    // H1 (upper-left) and H2 (lower-left) both have V = (0,0) as nearest visible anchor.
    Mesh2D m;
    m.points = {
        {-10, -8}, {10, -8}, {10, -1}, {0, 0}, {10, 1}, {10, 8}, {-10, 8},
        {-5, 1}, {-5, 3}, {upperRightU, 3}, {upperRightU, 1},
        {-5, -3}, {-5, -1}, {lowerRightU, -1}, {lowerRightU, -3},
    };
    m.loops = {
        {0, 1, 2, 3, 4, 5, 6},
        {7, 8, 9, 10},
        {11, 12, 13, 14},
    };
    m.capTris = {
        {0, 11, 12}, {0, 12, 7}, {0, 7, 6}, {6, 7, 8},
        {0, 1, 14}, {0, 14, 11}, {1, 2, 14}, {2, 3, 14}, {3, 13, 14},
        {3, 12, 13}, {3, 7, 12}, {3, 10, 7},
        {3, 4, 10}, {4, 5, 10}, {5, 9, 10}, {5, 6, 9}, {6, 8, 9},
    };
    return m;
}

void testSharedAnchor()
{
    // Case A: upper hole has larger u (-2 > -3), joined first; lower hole takes sector 1.
    const Mesh2D shapeA = buildSharedAnchorTwoHoles(-2.0, -3.0);
    assertSlice(extrude(shapeA, {0, 1, 2}), 2, "TEST3A_H1_H2");
    assertSlice(extrude(shapeA, {0, 2, 1}), 2, "TEST3A_H2_H1");

    // Case B: lower hole has larger u (-2 > -3), joined first; upper hole MUST take sector 2.
    const Mesh2D shapeB = buildSharedAnchorTwoHoles(-3.0, -2.0);
    assertSlice(extrude(shapeB, {0, 1, 2}), 2, "TEST3B_H1_H2");
    assertSlice(extrude(shapeB, {0, 2, 1}), 2, "TEST3B_H2_H1");

    // Case C: equal rightmost u (-2 == -2), tie-broken by max v.
    const Mesh2D shapeC = buildSharedAnchorTwoHoles(-2.0, -2.0);
    assertSlice(extrude(shapeC, {0, 1, 2}), 2, "TEST3C_H1_H2");
    assertSlice(extrude(shapeC, {0, 2, 1}), 2, "TEST3C_H2_H1");
}

Solid buildRegularPrism(Index sides)
{
    Solid solid;
    solid.vertices.reserve(2 * sides + 2);
    for (Index i = 0; i < sides; ++i)
    {
        const double angle = 2.0 * std::numbers::pi * static_cast<double>(i) / static_cast<double>(sides);
        const double x = std::cos(angle);
        const double y = std::sin(angle);
        solid.vertices.push_back(makeVertex(x, y, -1.0));
    }
    for (Index i = 0; i < sides; ++i)
    {
        const double angle = 2.0 * std::numbers::pi * static_cast<double>(i) / static_cast<double>(sides);
        const double x = std::cos(angle);
        const double y = std::sin(angle);
        solid.vertices.push_back(makeVertex(x, y, 1.0));
    }
    const Index botCenter = 2 * sides;
    const Index topCenter = 2 * sides + 1;
    solid.vertices.push_back(makeVertex(0.0, 0.0, -1.0));
    solid.vertices.push_back(makeVertex(0.0, 0.0, 1.0));
    solid.faces.reserve(4 * sides);
    for (Index i = 0; i < sides; ++i)
    {
        const Index j = (i + 1) % sides;
        solid.faces.push_back({{i, j, sides + j}});
        solid.faces.push_back({{i, sides + j, sides + i}});
        solid.faces.push_back({{botCenter, j, i}});
        solid.faces.push_back({{topCenter, sides + i, sides + j}});
    }
    return solid;
}

void testHighSubdivisionPrisms()
{
    // 2048 sides -> 4096 rim intersection vertices; 4096 sides -> 8192 rim intersection vertices.
    assertSlice(buildRegularPrism(2048), 0, "TEST4a_2048");
    assertSlice(buildRegularPrism(4096), 0, "TEST4a_4096");
}

void testTraceGuard()
{
    Cover cover;
    cover.xy = {{0, 0}, {1, 0}, {0, 1}, {1, 1}};
    Loop openChain{1, 2, absent, absent};
    require(!cover.trace(openChain), "open chain must fail");
    Loop outOfBounds{1, 99, 0, absent};
    require(!cover.trace(outOfBounds), "out of bounds must fail");
    Loop twoCycle{1, 0, absent, absent};
    require(!cover.trace(twoCycle), "two-cycle must fail");
}

void testInSector()
{
    // Convex 90 deg: prev=(0,1), V=(0,0), next=(1,0) -> interior is u>0 && v>0.
    require(inSector({0, 1}, {0, 0}, {1, 0}, {1, 1}), "convex interior");
    require(!inSector({0, 1}, {0, 0}, {1, 0}, {-1, 1}), "convex exterior Q2");
    require(!inSector({0, 1}, {0, 0}, {1, 0}, {1, -1}), "convex exterior Q4");
    require(!inSector({0, 1}, {0, 0}, {1, 0}, {0, 2}), "convex on prev ray");
    require(!inSector({0, 1}, {0, 0}, {1, 0}, {2, 0}), "convex on next ray");

    // Reflex 270 deg: prev=(1,0), V=(0,0), next=(0,1) -> exterior is u>=0 && v>=0.
    require(!inSector({1, 0}, {0, 0}, {0, 1}, {1, 1}), "reflex exterior Q1");
    require(!inSector({1, 0}, {0, 0}, {0, 1}, {2, 0}), "reflex on prev ray");
    require(!inSector({1, 0}, {0, 0}, {0, 1}, {0, 2}), "reflex on next ray");
    require(inSector({1, 0}, {0, 0}, {0, 1}, {-1, 1}), "reflex interior Q2");
    require(inSector({1, 0}, {0, 0}, {0, 1}, {-1, 0}), "reflex opposite prev");
    require(inSector({1, 0}, {0, 0}, {0, 1}, {-1, -1}), "reflex interior Q3");
    require(inSector({1, 0}, {0, 0}, {0, 1}, {0, -1}), "reflex opposite next");
    require(inSector({1, 0}, {0, 0}, {0, 1}, {1, -1}), "reflex interior Q4");

    // Straight 180 deg: prev=(-1,0), V=(0,0), next=(1,0) -> interior is v>0.
    require(inSector({-1, 0}, {0, 0}, {1, 0}, {0, 1}), "straight interior");
    require(!inSector({-1, 0}, {0, 0}, {1, 0}, {0, -1}), "straight exterior");
    require(!inSector({-1, 0}, {0, 0}, {1, 0}, {2, 0}), "straight collinear");

    // Slit 360 deg: prev=(1,0), V=(0,0), next=(1,0) -> everything except +u ray.
    require(!inSector({1, 0}, {0, 0}, {1, 0}, {2, 0}), "slit on ray");
    require(inSector({1, 0}, {0, 0}, {1, 0}, {-2, 0}), "slit opposite ray");
    require(inSector({1, 0}, {0, 0}, {1, 0}, {0, 1}), "slit above");
    require(inSector({1, 0}, {0, 0}, {1, 0}, {0, -1}), "slit below");
}

void testSharedAnchorThreeHoles()
{
    // Three holes sharing reflex anchor V=(0,0), tested across all 6 loop permutations.
    Mesh2D m;
    m.points = {
        {-10, -8}, {10, -8}, {10, -1}, {0, 0}, {10, 1}, {10, 8}, {-10, 8},
        {-5, 2}, {-5, 4}, {-3, 4}, {-3, 2},
        {-6, -0.5}, {-6, 0.5}, {-2, 0.5}, {-2, -0.5},
        {-5, -4}, {-5, -2}, {-2.5, -2}, {-2.5, -4},
    };
    m.loops = {
        {0, 1, 2, 3, 4, 5, 6},
        {7, 8, 9, 10},
        {11, 12, 13, 14},
        {15, 16, 17, 18},
    };
    m.capTris = {
        {0, 15, 16}, {0, 16, 11}, {0, 11, 12}, {0, 12, 7}, {0, 7, 6}, {6, 7, 8},
        {0, 1, 18}, {0, 18, 15}, {1, 2, 18}, {2, 3, 18}, {3, 17, 18}, {3, 16, 17},
        {3, 14, 16}, {14, 11, 16}, {3, 13, 14},
        {3, 10, 13}, {10, 7, 13}, {7, 12, 13},
        {3, 4, 10}, {4, 5, 10}, {5, 9, 10}, {5, 6, 9}, {6, 8, 9},
    };
    std::vector<Index> holes{1, 2, 3};
    do
    {
        std::vector<Index> order{0, holes[0], holes[1], holes[2]};
        assertSlice(extrude(m, order), 3, "TEST3_THREE_HOLES");
    } while (std::next_permutation(holes.begin(), holes.end()));
}
} // namespace

int main()
{
    testInSector();
    testTraceGuard();
    testOccludedDualHoles();
    testSharedAnchor();
    testSharedAnchorThreeHoles();
    testHighSubdivisionPrisms();
    std::cout << "{\"status\":\"PASS\",\"tests\":[\"in_sector\",\"trace_guard\",\"TEST2\",\"TEST3\",\"TEST3_3H\",\"TEST4a\"]}\n";
    return 0;
}
