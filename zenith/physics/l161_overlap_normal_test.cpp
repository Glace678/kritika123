// 【模块职责】验证 convex_distance 与 sweep 在初始重叠态下返回真实最小穿透分离法线（MTV）。
// 【上游入口与下游输出】直接包含 sweep.hpp（含 convex_distance.hpp），独立编译运行并输出各边界用例角度误差。
// 【线程模型与不变量】无共享状态；所有重叠结果法线须为单位有限向量且与真实面法线夹角小于 1°。
// 【安全修改指南（供人类与轻量 AI 阅读）】g++ -std=c++20 -O3 -Wall -Wextra -Werror zenith/physics/l161_overlap_normal_test.cpp -o /tmp/l161_test && /tmp/l161_test
#include "sweep.hpp"
#include <cmath>
#include <cstdio>

namespace
{
using namespace zenith::geometry;
using zenith::physics::Rotation;
using zenith::physics::Vector;

constexpr double kPi = 3.14159265358979323846;

double angleDeg(Vector a, Vector b)
{
    const double la = a.norm();
    const double lb = b.norm();
    if (!(la > 0. && lb > 0.))
        return 180.;
    const double cosVal = std::clamp(a.dot(b) / (la * lb), -1., 1.);
    return std::acos(cosVal) * (180. / kPi);
}

bool isUnitFinite(Vector v)
{
    const double n = v.norm();
    return std::isfinite(v.x) && std::isfinite(v.y) && std::isfinite(v.z) &&
           std::isfinite(n) && std::abs(n - 1.) < 1.e-9;
}

bool checkNormal(const char *label, Vector actual, Vector expected, double maxDeg)
{
    const double err = angleDeg(actual, expected);
    if (!isUnitFinite(actual) || !(err < maxDeg))
    {
        std::fprintf(stderr, "FAIL [%s]: actual=(%.6f,%.6f,%.6f) expected=(%.6f,%.6f,%.6f) err=%.4f deg\n",
                     label, actual.x, actual.y, actual.z, expected.x, expected.y, expected.z, err);
        return false;
    }
    std::printf("PASS [%s]: normal=(%.6f,%.6f,%.6f) err=%.6f deg\n",
                label, actual.x, actual.y, actual.z, err);
    return true;
}

bool testThinWallInv03()
{
    const auto wallVerts = boxVertices({0.1, 10.0, 10.0});
    const auto charVerts = boxVertices({0.2, 0.2, 0.2});
    const Convex wall{wallVerts, {0., 0., 0.}, {}};
    const Convex actorPos{charVerts, {0.29, 8.0, 0.0}, {}};
    const Convex actorNeg{charVerts, {-0.29, -8.0, 0.0}, {}};

    const auto dPos = distance(actorPos, wall, 1.e-12);
    const auto dNeg = distance(actorNeg, wall, 1.e-12);
    bool ok = dPos.lower == 0. && dPos.upper <= 1.e-12 &&
              checkNormal("INV-03 distance +X", dPos.normal, {1, 0, 0}, 1.0) &&
              checkNormal("INV-03 distance -X", dNeg.normal, {-1, 0, 0}, 1.0);

    const Travel wallTravel{wallVerts, {0., 0., 0.}, {}, {}, {}, wallVerts.front().norm()};
    const Travel intoWall{charVerts, {0.29, 8.0, 0.0}, {-1., 0., 0.}, {}, {}, charVerts.front().norm()};
    const Travel awayWall{charVerts, {0.29, 8.0, 0.0}, {1., 0., 0.}, {}, {}, charVerts.front().norm()};
    const auto sInto = sweep(intoWall, wallTravel, 0.);
    const auto sAway = sweep(awayWall, wallTravel, 0.);
    ok = ok && sInto.status == 1 && sInto.fraction == 0. &&
         checkNormal("INV-03 sweep into wall", sInto.normal, {1, 0, 0}, 1.0) &&
         sAway.status == 1 && sAway.fraction == 0. &&
         checkNormal("INV-03 sweep away from wall", sAway.normal, {1, 0, 0}, 1.0);
    return ok;
}

bool testRotatedThinPlate()
{
    const auto wallVerts = boxVertices({0.1, 10.0, 10.0});
    const auto charVerts = boxVertices({0.2, 0.2, 0.2});
    const Rotation rotY = zenith::physics::exponential({0., 37. * kPi / 180., 0.}).normalized();
    const Rotation rot3d = zenith::physics::exponential({0.35, -0.62, 0.48}).normalized();

    bool ok = true;
    const Rotation rots[2]{rotY, rot3d};
    const char *names[2]{"rotated plate Y-37deg", "rotated plate 3D"};
    for (int k = 0; k < 2; ++k)
    {
        const Vector nWall = rots[k].apply({1, 0, 0});
        const Vector tWall = rots[k].apply({0, 1, 0});
        const Vector actorCenter = nWall * 0.29 + tWall * 8.0;
        const Convex wall{wallVerts, {}, rots[k]};
        const Convex actor{charVerts, actorCenter, rots[k]};
        const auto d = distance(actor, wall, 1.e-12);
        ok = ok && d.upper <= 1.e-12 && checkNormal(names[k], d.normal, nWall, 1.0);

        const Travel tA{charVerts, actorCenter, nWall * -0.5, rots[k], {}, charVerts.front().norm()};
        const Travel tB{wallVerts, {}, {}, rots[k], {}, wallVerts.front().norm()};
        const auto s = sweep(tA, tB, 0.);
        ok = ok && s.status == 1 && s.fraction == 0. &&
             checkNormal("rotated plate sweep", s.normal, nWall, 1.0);
    }

    // Mismatched rotation: octahedron rotated differently against rotated thin plate (0.01 m overlap)
    const Vector octVerts[6]{{0.2, 0, 0}, {-0.2, 0, 0}, {0, 0.2, 0}, {0, -0.2, 0}, {0, 0, 0.2}, {0, 0, -0.2}};
    const Vector nWall = rot3d.apply({1, 0, 0});
    const Vector tWall = rot3d.apply({0, 1, 0});
    const Convex wall{wallVerts, {}, rot3d};
    const Convex octAtOrigin{octVerts, {}, rotY};
    const double octExtent = octAtOrigin.support(nWall).dot(nWall);
    const Convex oct{octVerts, nWall * (0.1 + octExtent - 0.01) + tWall * 7.5, rotY};
    const auto dOct = distance(oct, wall, 1.e-12);
    ok = ok && dOct.upper <= 1.e-12 && checkNormal("rotated plate vs octahedron", dOct.normal, nWall, 1.0);
    return ok;
}

bool testCoincidentCentersAndDegenerate()
{
    const auto cubeVerts = boxVertices({0.5, 0.5, 0.5});
    const auto wallVerts = boxVertices({0.1, 10.0, 10.0});
    const Vector originPt[1]{{0., 0., 0.}};

    const Convex cubeA{cubeVerts, {}, {}};
    const auto dCube = distance(cubeA, cubeA, 1.e-12);
    bool ok = dCube.upper <= 1.e-12 && isUnitFinite(dCube.normal);
    std::printf("%s [coincident cubes]: normal=(%.6f,%.6f,%.6f)\n",
                ok ? "PASS" : "FAIL", dCube.normal.x, dCube.normal.y, dCube.normal.z);

    const Convex wallA{wallVerts, {}, {}};
    const auto dWall = distance(wallA, wallA, 1.e-12);
    const Vector expectedThin = dWall.normal.x >= 0. ? Vector{1, 0, 0} : Vector{-1, 0, 0};
    ok = ok && dWall.upper <= 1.e-12 && checkNormal("coincident thin walls", dWall.normal, expectedThin, 1.0);

    const Convex ptA{originPt, {}, {}};
    const auto dPt = distance(ptA, ptA, 1.e-12);
    ok = ok && dPt.upper <= 1.e-12 && isUnitFinite(dPt.normal);
    std::printf("%s [coincident points]: normal=(%.6f,%.6f,%.6f)\n",
                isUnitFinite(dPt.normal) ? "PASS" : "FAIL", dPt.normal.x, dPt.normal.y, dPt.normal.z);

    const Convex ptInWall{originPt, {0.09, 8.0, 0.0}, {}};
    const auto dPtWall = distance(ptInWall, wallA, 1.e-12);
    ok = ok && dPtWall.upper <= 1.e-12 && checkNormal("point inside thin wall", dPtWall.normal, {1, 0, 0}, 1.0);

    const auto charVerts = boxVertices({0.2, 0.2, 0.2});
    const Convex touching{charVerts, {0.30, 8.0, 0.0}, {}};
    const auto dTouch = distance(touching, wallA, 1.e-12);
    ok = ok && dTouch.upper <= 1.e-12 && checkNormal("exact surface touch", dTouch.normal, {1, 0, 0}, 1.0);

    const Vector quadVerts[4]{{0, -1, -1}, {0, 1, -1}, {0, 1, 1}, {0, -1, 1}};
    const Convex qA{quadVerts, {0., 0.5, 0.}, {}};
    const Convex qB{quadVerts, {0., 0., 0.}, {}};
    const auto dQuad = distance(qA, qB, 1.e-12);
    const Vector expectedQuad = dQuad.normal.x >= 0. ? Vector{1, 0, 0} : Vector{-1, 0, 0};
    ok = ok && dQuad.upper <= 1.e-12 && checkNormal("coplanar 2D quads", dQuad.normal, expectedQuad, 1.0);
    return ok;
}
} // namespace

int main()
{
    const bool ok = testThinWallInv03() && testRotatedThinPlate() && testCoincidentCentersAndDegenerate();
    if (!ok)
    {
        std::fprintf(stderr, "l161_overlap_normal_test FAILED\n");
        return 1;
    }
    std::printf("ALL l161_overlap_normal_test PASSED\n");
    return 0;
}
