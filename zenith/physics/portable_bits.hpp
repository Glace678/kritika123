// 【模块职责】在具备 C++20 位转换的编译器使用标准实现，并为旧标准库提供等宽位复制。
// 【上游入口与下游输出】快照、回放和镜头时长传入标量或可平凡复制类型，得到相同对象表示。
// 【线程模型与不变量】只操作调用栈；位模式不经过浮点算术，不改变字节次序或格式。
// 【安全修改指南】旧路径只能用于可平凡默认构造的结果；修改后核对 NaN、正负零、回放与轨迹。
#pragma once

#include <bit>
#include <cstring>
#include <type_traits>

namespace zenith::bits
{
template<class To, class From>
concept SameRepresentation = sizeof(To) == sizeof(From) && std::is_trivially_copyable_v<To>
    && std::is_trivially_copyable_v<From>;

#if defined(__cpp_lib_bit_cast) && __cpp_lib_bit_cast >= 201806L
template<class To, class From>
    requires SameRepresentation<To, From>
constexpr To copy(const From &source) noexcept
{
    return std::bit_cast<To>(source);
}
#else
template<class To, class From>
    requires (SameRepresentation<To, From> && std::is_trivially_default_constructible_v<To>)
inline To copy(const From &source) noexcept
{
    To result;
    std::memcpy(&result, &source, sizeof(result));
    return result;
}
#endif
}
