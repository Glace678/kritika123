// 【模块职责】从规范化 UTF-8 资源名独立计算小端 XXH64。
// 【上游入口与下游输出】完整索引校验及每次原生路径查找使用相同入口；调用者传入规范化字节。
// 【线程模型与不变量】无全局可写状态，不直接把非对齐指针转为整数指针。
// 【安全修改指南（供人类与轻量 AI 阅读）】变更后必须比对零长、跨条带和全部真实键的 Python 结果。
#pragma once

#include <cstdint>
#include <cstring>
#include <string_view>

namespace zenith::stream {
using U64 = std::uint64_t;
using U32 = std::uint32_t;
using Byte = std::uint8_t;

constexpr U64 kP1 = 11400714785074694791ULL;
constexpr U64 kP2 = 14029467366897019727ULL;
constexpr U64 kP3 = 1609587929392839161ULL;
constexpr U64 kP4 = 9650029242287828579ULL;
constexpr U64 kP5 = 2870177450012600261ULL;

template<class T>
inline T little(const void* data) {
    T word;
    std::memcpy(&word, data, sizeof(T));
    return word;
}

inline U64 rotate(U64 value, int count) {
    return (value << count) | (value >> (64 - count));
}

inline U64 lane(U64 state, U64 word) {
    return rotate(state + kP2 * word, 31) * kP1;
}

inline U64 finalize(U64 value) {
    value = (value ^ (value >> 33)) * kP2;
    value = (value ^ (value >> 29)) * kP3;
    return value ^ (value >> 32);
}

inline U64 stripes(const char* data, std::size_t end) {
    U64 a = kP1 + kP2;
    U64 b = kP2;
    U64 c = 0;
    U64 d = 0 - kP1;
    for (std::size_t n = 0; n < end; n += 32) {
        a = lane(a, little<U64>(data + n));
        b = lane(b, little<U64>(data + n + 8));
        c = lane(c, little<U64>(data + n + 16));
        d = lane(d, little<U64>(data + n + 24));
    }
    U64 value = rotate(a, 1) + rotate(b, 7) + rotate(c, 12) + rotate(d, 18);
    value = (value ^ lane(0, a)) * kP1 + kP4;
    value = (value ^ lane(0, b)) * kP1 + kP4;
    value = (value ^ lane(0, c)) * kP1 + kP4;
    return (value ^ lane(0, d)) * kP1 + kP4;
}

inline U64 xxh64(std::string_view name) {
    std::size_t at = name.size() & ~std::size_t(31);
    U64 hash = at == 0 ? kP5 : stripes(name.data(), at);
    hash += name.size();
    while (at + 8 <= name.size()) {
        U64 word = little<U64>(name.data() + at);
        hash = rotate(hash ^ lane(0, word), 27) * kP1 + kP4;
        at += 8;
    }
    if (at + 4 <= name.size()) {
        U64 word = little<U32>(name.data() + at);
        hash = rotate(hash ^ (word * kP1), 23) * kP2 + kP3;
        at += 4;
    }
    for (; at < name.size(); ++at) {
        hash = rotate(hash ^ (Byte(name[at]) * kP5), 11) * kP1;
    }
    return finalize(hash);
}
}  // namespace zenith::stream
