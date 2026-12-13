#pragma once
#include <algorithm>
#include <cmath>

struct V
{
    float x, y, z;
    float axis(int i) const
    {
        if (i == 0)
        {
            return x;
        }
        if (i == 1)
        {
            return y;
        }
        return z;
    }
    V operator-() const
    {
        return {-x, -y, -z};
    }
    V operator+(V b) const
    {
        return {x + b.x, y + b.y, z + b.z};
    }
    V operator-(V b) const
    {
        return {x - b.x, y - b.y, z - b.z};
    }
    V operator*(float f) const
    {
        return {x * f, y * f, z * f};
    }
    V &operator+=(V v)
    {
        return *this = *this + v;
    }
    V &operator-=(V v)
    {
        return *this = *this - v;
    }
};
inline float dot(V a, V b)
{
    return a.x * b.x + a.y * b.y + a.z * b.z;
}
inline V cross(V a, V b)
{
    return {a.y * b.z - a.z * b.y, a.z * b.x - a.x * b.z, a.x * b.y - a.y * b.x};
}
inline float mag2(V a)
{
    return dot(a, a);
}
inline V unit(V a)
{
    return a * (1.f / std::sqrt(std::max(1e-24f, mag2(a))));
}
inline V low(V a, V b)
{
    return {std::min(a.x, b.x), std::min(a.y, b.y), std::min(a.z, b.z)};
}
inline V high(V a, V b)
{
    return {std::max(a.x, b.x), std::max(a.y, b.y), std::max(a.z, b.z)};
}
inline V along(int i, float v = 1.f)
{
    return {i == 0 ? v : 0.f, i == 1 ? v : 0.f, i == 2 ? v : 0.f};
}
inline bool finite(V a)
{
    return std::isfinite(a.x) && std::isfinite(a.y) && std::isfinite(a.z);
}
