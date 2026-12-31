// 【职责】零外部依赖 C++20 FIPS 180-4 SHA-256 与 RFC 2104 HMAC-SHA256 实现。
// 【上下游】仅供 l170_macro_witness.cpp 封口与核验链式摘要及独立测试向量自检调用。
// 【不变量】全栈定长缓冲、零堆分配、无全局可变状态，Linux ELF 与 MinGW 行为一致。
// 【修改指南】须通过 NIST FIPS 180-4 与 RFC 4231 标准测试向量；禁止引入外部加密库。
#pragma once

#include <array>
#include <cstddef>
#include <cstdint>
#include <cstring>

namespace p18::l170 {

constexpr std::array<uint32_t, 64> kSha256K = {
    0x428a2f98u, 0x71374491u, 0xb5c0fbcfu, 0xe9b5dba5u, 0x3956c25bu, 0x59f111f1u, 0x923f82a4u, 0xab1c5ed5u,
    0xd807aa98u, 0x12835b01u, 0x243185beu, 0x550c7dc3u, 0x72be5d74u, 0x80deb1feu, 0x9bdc06a7u, 0xc19bf174u,
    0xe49b69c1u, 0xefbe4786u, 0x0fc19dc6u, 0x240ca1ccu, 0x2de92c6fu, 0x4a7484aau, 0x5cb0a9dcu, 0x76f988dau,
    0x983e5152u, 0xa831c66du, 0xb00327c8u, 0xbf597fc7u, 0xc6e00bf3u, 0xd5a79147u, 0x06ca6351u, 0x14292967u,
    0x27b70a85u, 0x2e1b2138u, 0x4d2c6dfcu, 0x53380d13u, 0x650a7354u, 0x766a0abbu, 0x81c2c92eu, 0x92722c85u,
    0xa2bfe8a1u, 0xa81a664bu, 0xc24b8b70u, 0xc76c51a3u, 0xd192e819u, 0xd6990624u, 0xf40e3585u, 0x106aa070u,
    0x19a4c116u, 0x1e376c08u, 0x2748774cu, 0x34b0bcb5u, 0x391c0cb3u, 0x4ed8aa4au, 0x5b9cca4fu, 0x682e6ff3u,
    0x748f82eeu, 0x78a5636fu, 0x84c87814u, 0x8cc70208u, 0x90befffau, 0xa4506cebu, 0xbef9a3f7u, 0xc67178f2u,
};

inline constexpr uint32_t rotr32(uint32_t x, uint32_t n) noexcept {
    return (x >> n) | (x << (32u - n));
}

inline uint32_t read_be32(const uint8_t* p) noexcept {
    return (static_cast<uint32_t>(p[0]) << 24) | (static_cast<uint32_t>(p[1]) << 16) |
           (static_cast<uint32_t>(p[2]) << 8) | static_cast<uint32_t>(p[3]);
}

inline void write_be32(uint8_t* p, uint32_t v) noexcept {
    p[0] = static_cast<uint8_t>((v >> 24) & 0xffu);
    p[1] = static_cast<uint8_t>((v >> 16) & 0xffu);
    p[2] = static_cast<uint8_t>((v >> 8) & 0xffu);
    p[3] = static_cast<uint8_t>(v & 0xffu);
}

inline void write_be64(uint8_t* p, uint64_t v) noexcept {
    write_be32(p, static_cast<uint32_t>(v >> 32));
    write_be32(p + 4, static_cast<uint32_t>(v & 0xffffffffu));
}

struct Sha256State {
    uint32_t h[8]{0x6a09e667u, 0xbb67ae85u, 0x3c6ef372u, 0xa54ff53au,
                  0x510e527fu, 0x9b05688cu, 0x1f83d9abu, 0x5be0cd19u};
    uint8_t block[64]{};
    size_t block_len = 0;
    uint64_t total_bytes = 0;

    void compress(const uint8_t chunk[64]) noexcept {
        uint32_t w[64]{};
        for (size_t i = 0; i < 16; ++i) {
            w[i] = read_be32(chunk + i * 4);
        }
        for (size_t i = 16; i < 64; ++i) {
            const uint32_t s0 = rotr32(w[i - 15], 7) ^ rotr32(w[i - 15], 18) ^ (w[i - 15] >> 3);
            const uint32_t s1 = rotr32(w[i - 2], 17) ^ rotr32(w[i - 2], 19) ^ (w[i - 2] >> 10);
            w[i] = w[i - 16] + s0 + w[i - 7] + s1;
        }
        uint32_t a = h[0], b = h[1], c = h[2], d = h[3];
        uint32_t e = h[4], f = h[5], g = h[6], k = h[7];
        for (size_t i = 0; i < 64; ++i) {
            const uint32_t s1 = rotr32(e, 6) ^ rotr32(e, 11) ^ rotr32(e, 25);
            const uint32_t ch = (e & f) ^ ((~e) & g);
            const uint32_t t1 = k + s1 + ch + kSha256K[i] + w[i];
            const uint32_t s0 = rotr32(a, 2) ^ rotr32(a, 13) ^ rotr32(a, 22);
            const uint32_t maj = (a & b) ^ (a & c) ^ (b & c);
            const uint32_t t2 = s0 + maj;
            k = g;
            g = f;
            f = e;
            e = d + t1;
            d = c;
            c = b;
            b = a;
            a = t1 + t2;
        }
        h[0] += a;
        h[1] += b;
        h[2] += c;
        h[3] += d;
        h[4] += e;
        h[5] += f;
        h[6] += g;
        h[7] += k;
    }

    void update(const uint8_t* data, size_t len) noexcept {
        if (!data || len == 0) {
            return;
        }
        total_bytes += len;
        size_t offset = 0;
        if (block_len > 0) {
            const size_t take = (64 - block_len < len) ? (64 - block_len) : len;
            std::memcpy(block + block_len, data, take);
            block_len += take;
            offset += take;
            if (block_len == 64) {
                compress(block);
                block_len = 0;
            }
        }
        while (offset + 64 <= len) {
            compress(data + offset);
            offset += 64;
        }
        if (offset < len) {
            block_len = len - offset;
            std::memcpy(block, data + offset, block_len);
        }
    }

    void final(uint8_t out[32]) noexcept {
        const uint64_t total_bits = total_bytes * 8u;
        block[block_len++] = 0x80u;
        if (block_len > 56) {
            std::memset(block + block_len, 0, 64 - block_len);
            compress(block);
            block_len = 0;
        }
        std::memset(block + block_len, 0, 56 - block_len);
        write_be64(block + 56, total_bits);
        compress(block);
        for (size_t i = 0; i < 8; ++i) {
            write_be32(out + i * 4, h[i]);
        }
    }
};

inline void sha256(const uint8_t* data, size_t len, uint8_t out[32]) noexcept {
    Sha256State st{};
    st.update(data, len);
    st.final(out);
}

inline void hmac_sha256(const uint8_t* key, size_t key_len, const uint8_t* msg, size_t msg_len,
                        uint8_t out[32]) noexcept {
    uint8_t k_pad[64]{};
    if (key && key_len > 64) {
        sha256(key, key_len, k_pad);
    } else if (key && key_len > 0) {
        std::memcpy(k_pad, key, key_len);
    }
    uint8_t ipad[64]{};
    uint8_t opad[64]{};
    for (size_t i = 0; i < 64; ++i) {
        ipad[i] = static_cast<uint8_t>(k_pad[i] ^ 0x36u);
        opad[i] = static_cast<uint8_t>(k_pad[i] ^ 0x5cu);
    }
    uint8_t inner[32]{};
    Sha256State inner_st{};
    inner_st.update(ipad, 64);
    inner_st.update(msg, msg_len);
    inner_st.final(inner);

    Sha256State outer_st{};
    outer_st.update(opad, 64);
    outer_st.update(inner, 32);
    outer_st.final(out);
}

inline bool ct_equal_32(const uint8_t a[32], const uint8_t b[32]) noexcept {
    uint8_t diff = 0;
    for (size_t i = 0; i < 32; ++i) {
        diff |= static_cast<uint8_t>(a[i] ^ b[i]);
    }
    return diff == 0;
}

}  // namespace p18::l170
