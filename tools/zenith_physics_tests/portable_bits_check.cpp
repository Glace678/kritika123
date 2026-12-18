// 【模块职责】验证两种位转换路径的 IEEE 表示、等宽约束与逐位往返。
// 【上游入口与下游输出】直接运行原生测试；固定整数模式转为 float / double，再逐位对照。
// 【线程模型与不变量】无共享状态、无浮点运算；只检查已知安静 NaN，不声称跨 ABI 保留信号 NaN。
// 【安全修改指南】在现代路径与旧路径分别重跑；NaN、正负零、次正规与最大有限值均不能删减。
#include "../../zenith/physics/portable_bits.hpp"
#include <array>
#include <cstdint>
#include <iostream>
#include <limits>

template<class To, class From>
concept CanCopy = requires(const From &source)
{
    zenith::bits::copy<To>(source);
};
struct NotTrivial
{
    ~NotTrivial();
    std::uint64_t data;
};
static_assert(!CanCopy<std::uint64_t, std::uint32_t>);
static_assert(!CanCopy<std::uint64_t, NotTrivial>);
static_assert(sizeof(float) == 4 && std::numeric_limits<float>::is_iec559);
static_assert(sizeof(double) == 8 && std::numeric_limits<double>::is_iec559);

constexpr std::array<std::uint64_t, 12> words64 = {
    0, 0x8000000000000000ULL, 1, 0x8000000000000001ULL, 0x0010000000000000ULL,
    0x3ff0000000000000ULL, 0x7fefffffffffffffULL, 0xffefffffffffffffULL,
    0x7ff0000000000000ULL, 0xfff0000000000000ULL, 0x7ff8123456789abcULL, 0xfff8000000000001ULL,
};
constexpr std::array<std::uint32_t, 12> words32 = {
    0, 0x80000000U, 1, 0x80000001U, 0x00800000U, 0x3f800000U, 0x7f7fffffU, 0xff7fffffU,
    0x7f800000U, 0xff800000U, 0x7fc12345U, 0xffc00001U,
};
#if defined(__cpp_lib_bit_cast) && __cpp_lib_bit_cast >= 201806L
static_assert(zenith::bits::copy<std::uint64_t>(-0.0) == words64[1]);
#endif

template<class Real, class Word, std::size_t Count>
bool check(const std::array<Word, Count> &corpus)
{
    for (const Word input : corpus)
    {
        const Real value = zenith::bits::copy<Real>(input);
        Word reference = 0;
        std::memcpy(&reference, &value, sizeof(reference));
        if (reference != input || zenith::bits::copy<Word>(value) != input)
        {
            return false;
        }
    }
    return true;
}

int main()
{
    if (!check<float>(words32) || !check<double>(words64))
    {
        return 1;
    }
#if defined(__cpp_lib_bit_cast) && __cpp_lib_bit_cast >= 201806L
    std::cout << "portable_bits=standard vectors=24\n";
#else
    std::cout << "portable_bits=memcpy vectors=24\n";
#endif
}
