#include "rigid.hpp"
#include <cassert>
#include <cstdio>
#include <vector>
#include <array>
#include <limits>
int main()
{
    float cube[24], other[24], out[4];
    for (int i = 0; i < 8; ++i)
    {
        for (int j = 0; j < 3; ++j)
        {
            cube[3 * i + j] = i & (1 << j) ? .5f : -.5f;
        }
    }

    for (int k = 1; k <= 19; k++)
    {
        float delta = k * .1f;
        for (int i = 0; i < 24; ++i)
        {
            float offset = .03f;
            if (i % 3 == 0)
            {
                offset = delta;
            }
            else if (i % 3 == 1)
            {
                offset = .02f;
            }
            other[i] = cube[i] + offset;
        }

        int hit = kp_convex(cube, 8, other, 8, out);
        if (k < 10)
        {
            assert(hit == 1);
            assert(std::abs(out[3] - (1 - delta)) < 1.e-4f);
        }
        if (k > 10)
        {
            assert(hit == 0);
        }
    }
    float enter;
    V n{};
    assert(body::sweep({-9, 0, 0}, {20, 0, 0}, {.1f, 1, 1}, enter, n));
    assert(n.x == -1.f && std::abs(enter - .445f) < 1.e-6f);
    assert(!body::sweep({-9, 3, 0}, {20, 0, 0}, {.1f, 1, 1}, enter, n));
    auto a = kp_create(7, 0), b = kp_create(7, 1);
    assert(a && b);
    assert(!kp_splash(a, -1, 128, 1) && !kp_splash(a, 128, 128, std::numeric_limits<float>::quiet_NaN()));
    for (int i = 0; i < 300; ++i)
    {
        assert(kp_step(a) && kp_step(b));
    }
    std::vector<char> sa(kp_snapshot(a, nullptr, 0)), sb(sa.size());
    kp_snapshot(a, sa.data(), sa.size());
    kp_snapshot(b, sb.data(), sb.size());
    assert(sa == sb);
    assert(kp_counter(a, 1) > 4000 && kp_counter(a, 2) > 1000);
    std::printf("convex, CCD, water, cold scalar vs %d-wide SIMD identical after 300 ticks\n", kp_simd(a));
    kp_destroy(a);
    kp_destroy(b);
}
