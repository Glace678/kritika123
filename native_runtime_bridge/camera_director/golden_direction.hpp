// 【职责】按任意 32 位序号计算黄金角方向，避免首帧每个字幕单独求正弦余弦。
// 【上下游】字幕版面输入稳定序号，返回 x/y 单位方向。
// 【不变量】四张只读字节表为所有线程共享，无堆、无线程首次分配或缓存碰槽。
// 【核验】对比解析三角函数与相同双房几何；零尖峰仍须真实 Windows 计时。
#pragma once
#include <array>
#include <cstdint>
namespace zenith::golden {
struct Rotation {
  double x, y;
};

constexpr Rotation multiply(Rotation a, Rotation b) {
  return {a.x * b.x - a.y * b.y, a.x * b.y + a.y * b.x};
}

constexpr auto table() {
  // sin/cos(theta * 256^i), theta = 2.39996322972865332 radians.
  constexpr Rotation increment[] = {{-0.7373688780783201, 0.6754902942615235},
                                    {0.2076999399703227, -0.9781925858113648},
                                    {-0.9881621149977958, -0.15341328000887955},
                                    {-0.15892526146410296, 0.9872906164187759}};
  std::array<std::array<Rotation, 256>, 4> result{};
  for (unsigned byte = 0; byte < 4; ++byte) {
    auto &row = result[byte];
    row[0] = {1., 0.};
    for (unsigned digit = 1; digit < 256; ++digit) {
      row[digit] = multiply(row[digit - 1], increment[byte]);
    }
  }
  return result;
}
inline constexpr auto bytes = table();

// Each of at most four unit rotations stays bounded; even accumulated rounding is far below two.
constexpr bool boundedTable() {
  for (const auto &row : bytes) {
    for (const auto &r : row) {
      if (r.x * r.x + r.y * r.y > 1.000001) {
        return false;
      }
    }
  }
  return true;
}
static_assert(boundedTable());

inline Rotation direction(std::uint32_t serial) {
  Rotation r = bytes[0][serial & 255u];
  for (unsigned byte = 1; (serial >>= 8) != 0; ++byte) {
    r = multiply(r, bytes[byte][serial & 255u]);
  }
  return r;
}
} // namespace zenith::golden
