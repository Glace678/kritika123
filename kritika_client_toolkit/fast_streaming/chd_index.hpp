// 【模块职责】在只读映射上执行常数有界的 CHD 地址寻址；只返回定位记录。
// 【上游入口与下游输出】加载时强制核验内嵌 SHA-256、位移表与 64 位记录边界；未知键不命中，冲突和未核验内容禁止加载。
// 【线程模型与不变量】仅支持小端主机；首轮核验摘要、全桶页秩、rare 表与全槽边界，查找最多扫同一个 64 桶块。
// 【安全修改指南（供人类与轻量 AI 阅读）】修改槽编码需同步 Python 索引和全域独立复算，禁止隐藏非定位开销。
#pragma once
#include "chd_hash.hpp"
#include "chd_map.hpp"

namespace zenith::stream {
namespace detail {
inline U32 rotr32(U32 value, U32 bits) {
    return (value >> bits) | (value << (32u - bits));
}

inline U32 load_be32(const Byte* p) {
    return (U32(p[0]) << 24) | (U32(p[1]) << 16) | (U32(p[2]) << 8) | U32(p[3]);
}

inline void store_be32(Byte* p, U32 value) {
    p[0] = Byte(value >> 24);
    p[1] = Byte(value >> 16);
    p[2] = Byte(value >> 8);
    p[3] = Byte(value);
}

class Sha256 {
public:
    void update(const Byte* data, std::size_t length) {
        total_ += length;
        std::size_t pos = 0;
        if (buffered_ > 0) {
            std::size_t take = 64u - buffered_;
            if (take > length) {
                take = length;
            }
            std::memcpy(block_ + buffered_, data, take);
            buffered_ += take;
            pos += take;
            if (buffered_ == 64u) {
                compress(block_);
                buffered_ = 0;
            }
        }
        while (pos + 64u <= length) {
            compress(data + pos);
            pos += 64u;
        }
        if (pos < length) {
            buffered_ = length - pos;
            std::memcpy(block_, data + pos, buffered_);
        }
    }

    void final(Byte out[32]) {
        const U64 bits = total_ * 8ULL;
        block_[buffered_++] = 0x80u;
        if (buffered_ > 56u) {
            std::memset(block_ + buffered_, 0, 64u - buffered_);
            compress(block_);
            buffered_ = 0;
        }
        std::memset(block_ + buffered_, 0, 56u - buffered_);
        store_be32(block_ + 56u, U32(bits >> 32));
        store_be32(block_ + 60u, U32(bits));
        compress(block_);
        for (std::size_t i = 0; i < 8u; ++i) {
            store_be32(out + i * 4u, state_[i]);
        }
    }

private:
    void compress(const Byte* chunk) {
        static constexpr U32 kRound[64] = {
            0x428a2f98u, 0x71374491u, 0xb5c0fbcfu, 0xe9b5dba5u, 0x3956c25bu, 0x59f111f1u, 0x923f82a4u, 0xab1c5ed5u,
            0xd807aa98u, 0x12835b01u, 0x243185beu, 0x550c7dc3u, 0x72be5d74u, 0x80deb1feu, 0x9bdc06a7u, 0xc19bf174u,
            0xe49b69c1u, 0xefbe4786u, 0x0fc19dc6u, 0x240ca1ccu, 0x2de92c6fu, 0x4a7484aau, 0x5cb0a9dcu, 0x76f988dau,
            0x983e5152u, 0xa831c66du, 0xb00327c8u, 0xbf597fc7u, 0xc6e00bf3u, 0xd5a79147u, 0x06ca6351u, 0x14292967u,
            0x27b70a85u, 0x2e1b2138u, 0x4d2c6dfcu, 0x53380d13u, 0x650a7354u, 0x766a0abbu, 0x81c2c92eu, 0x92722c85u,
            0xa2bfe8a1u, 0xa81a664bu, 0xc24b8b70u, 0xc76c51a3u, 0xd192e819u, 0xd6990624u, 0xf40e3585u, 0x106aa070u,
            0x19a4c116u, 0x1e376c08u, 0x2748774cu, 0x34b0bcb5u, 0x391c0cb3u, 0x4ed8aa4au, 0x5b9cca4fu, 0x682e6ff3u,
            0x748f82eeu, 0x78a5636fu, 0x84c87814u, 0x8cc70208u, 0x90befffau, 0xa4506cebu, 0xbef9a3f7u, 0xc67178f2u
        };
        U32 w[64];
        for (std::size_t i = 0; i < 16u; ++i) {
            w[i] = load_be32(chunk + i * 4u);
        }
        for (std::size_t i = 16u; i < 64u; ++i) {
            const U32 s0 = rotr32(w[i - 15u], 7u) ^ rotr32(w[i - 15u], 18u) ^ (w[i - 15u] >> 3u);
            const U32 s1 = rotr32(w[i - 2u], 17u) ^ rotr32(w[i - 2u], 19u) ^ (w[i - 2u] >> 10u);
            w[i] = w[i - 16u] + s0 + w[i - 7u] + s1;
        }
        U32 a = state_[0], b = state_[1], c = state_[2], d = state_[3];
        U32 e = state_[4], f = state_[5], g = state_[6], h = state_[7];
        for (std::size_t i = 0; i < 64u; ++i) {
            const U32 s1 = rotr32(e, 6u) ^ rotr32(e, 11u) ^ rotr32(e, 25u);
            const U32 ch = (e & f) ^ ((~e) & g);
            const U32 t1 = h + s1 + ch + kRound[i] + w[i];
            const U32 s0 = rotr32(a, 2u) ^ rotr32(a, 13u) ^ rotr32(a, 22u);
            const U32 maj = (a & b) ^ (a & c) ^ (b & c);
            const U32 t2 = s0 + maj;
            h = g; g = f; f = e; e = d + t1;
            d = c; c = b; b = a; a = t1 + t2;
        }
        state_[0] += a; state_[1] += b; state_[2] += c; state_[3] += d;
        state_[4] += e; state_[5] += f; state_[6] += g; state_[7] += h;
    }

    U32 state_[8] = {
        0x6a09e667u, 0xbb67ae85u, 0x3c6ef372u, 0xa54ff53au,
        0x510e527fu, 0x9b05688cu, 0x1f83d9abu, 0x5be0cd19u
    };
    Byte block_[64]{};
    std::size_t buffered_ = 0;
    U64 total_ = 0;
};
}  // namespace detail

struct Record {
    U64 key;
    U64 offset;
    U32 stored;
    U32 decoded;
    std::uint16_t archive;
    Byte codec;
    Byte flags;
    U32 checksum;

    bool readable() const {
        if (flags != 1 || decoded > (128u << 20) || offset > ~U64(0) - U64(stored)) {
            return false;
        }
        if (codec == 0) {
            return stored == decoded;
        }
        if (codec == 1) {
            return stored > 0 && stored < decoded;
        }
        return false;
    }
};
static_assert(sizeof(Record) == 32);
static_assert(offsetof(Record, checksum) == 28);

class Index {
public:
    explicit Index(const Mapping& mapping) {
        const Byte* data = mapping.bytes();
        const U32 host = 1;
        if (mapping.size() < 64u || std::memcmp(data, "ZCHD14\0\2", 8) || *reinterpret_cast<const Byte*>(&host) != 1) {
            throw std::runtime_error("unknown CHD or host byte order");
        }
        total_ = little<U32>(data + 8);
        count_ = little<U32>(data + 12);
        const U32 exceptions = little<U32>(data + 16);
        salt_ = little<U32>(data + 20);
        const U32 slots = little<U32>(data + 24);
        archives_ = little<U32>(data + 28);
        if (!total_ || total_ > 4000000 || count_ != (total_ + 3) / 4 || exceptions > count_) {
            throw std::runtime_error("invalid domain");
        }
        const U32 blocks = (count_ + 63) / 64;
        const U32 directory = 64 + count_ + 4 * blocks;
        if (directory + 4 > mapping.size()) {
            throw std::runtime_error("short seed directory");
        }
        rare_count_ = little<U32>(data + directory);
        if (rare_count_ > exceptions) {
            throw std::runtime_error("excessive extended seeds");
        }
        const U32 aligned = (directory + 4 + exceptions + 8 * rare_count_ + 63) & ~63u;
        if (aligned != slots || salt_ >= 64 || archives_ == 0 || archives_ > 65535) {
            throw std::runtime_error("invalid index layout");
        }
        if (std::size_t(slots) + std::size_t(total_) * sizeof(Record) != mapping.size()) {
            throw std::runtime_error("index length mismatch");
        }
        verify_digest(data, mapping.size());
        seeds_ = data + 64;
        ranks_ = seeds_ + count_;
        overflow_ = data + directory + 4;
        rare_ = overflow_ + exceptions;
        records_ = data + slots;
        validate(exceptions);
    }

    U32 size() const {
        return total_;
    }

    inline U32 slot(U64 key) const {
        U64 word = salt_ ? finalize(key ^ salt_) : key;
        U32 bucket = U32((U64(U32(word)) * count_) >> 32);
        U32 seed = seeds_[bucket];
        if (seed >= 224) {
            seed = expand(bucket);
        }
        U64 step = ((word >> 17) ^ word) & 0xffffff;
        return U32(((word >> 32) + (seed & 255) * step + (seed >> 8)) % total_);
    }

    inline bool lookup(U64 fingerprint, Record& row) const {
        row = little<Record>(records_ + sizeof(Record) * slot(fingerprint));
        return row.key == fingerprint;
    }

    inline bool lookup(std::string_view name, Record& row) const {
        return lookup(xxh64(name), row);
    }

private:
    static void verify_digest(const Byte* data, std::size_t length) {
        detail::Sha256 hasher;
        hasher.update(data, 32u);
        hasher.update(data + 64u, length - 64u);
        Byte digest[32];
        hasher.final(digest);
        if (std::memcmp(digest, data + 32u, 32u) != 0) {
            throw std::runtime_error("index digest mismatch");
        }
    }

    void validate_rare() const {
        constexpr U32 kMinRareSeed = 224u + (255u << 5);
        U32 prev = 0;
        for (U32 i = 0; i < rare_count_; ++i) {
            const U32 bucket = little<U32>(rare_ + 8u * i);
            const U32 seed = little<U32>(rare_ + 8u * i + 4u);
            if (bucket >= count_ || (i > 0 && bucket <= prev) || seed < kMinRareSeed) {
                throw std::runtime_error("invalid extended seed");
            }
            prev = bucket;
        }
    }

    bool valid_record(const Record& row) const {
        if (row.codec == 255) {
            return row.offset == 0 && row.stored == 0 && row.decoded == 0 &&
                   row.archive == 65535 && row.flags == 0 && row.checksum == 0;
        }
        if (row.archive >= archives_ || row.offset > ~U64(0) - U64(row.stored)) {
            return false;
        }
        if (row.codec == 254) {
            return row.flags == 0 && row.checksum == 0;
        }
        if (row.flags != 1) {
            return false;
        }
        if (row.codec == 0) {
            return row.stored == row.decoded;
        }
        if (row.codec == 1) {
            return row.stored > 0 && row.stored < row.decoded;
        }
        return false;
    }

    void validate(U32 exceptions) const {
        validate_rare();
        U32 rank = 0;
        U32 seen_rare = 0;
        for (U32 i = 0; i < count_; ++i) {
            if (i % 64 == 0 && little<U32>(ranks_ + (i / 64) * 4) != rank) {
                throw std::runtime_error("invalid bucket rank");
            }
            if (seeds_[i] < 224) {
                continue;
            }
            if (rank >= exceptions) {
                throw std::runtime_error("bad overflow table");
            }
            if (overflow_[rank] == 255) {
                if (seen_rare >= rare_count_ || little<U32>(rare_ + 8u * seen_rare) != i) {
                    throw std::runtime_error("missing extended seed");
                }
                ++seen_rare;
            }
            ++rank;
        }
        if (rank != exceptions || seen_rare != rare_count_) {
            throw std::runtime_error("bad overflow table");
        }
        for (U32 i = 0; i < total_; ++i) {
            Record row = little<Record>(records_ + i * sizeof(Record));
            if (slot(row.key) != i || !valid_record(row)) {
                throw std::runtime_error("inconsistent CHD record");
            }
        }
    }

    U32 expand(U32 bucket) const {
        const U32 group = bucket / 64;
        U32 rank = little<U32>(ranks_ + 4 * group);
        for (U32 i = group * 64; i < bucket; ++i) {
            rank += seeds_[i] >= 224;
        }
        if (overflow_[rank] != 255) {
            return seeds_[bucket] + (U32(overflow_[rank]) << 5);
        }
        U32 first = 0;
        U32 end = rare_count_;
        while (first < end) {
            U32 mid = first + (end - first) / 2;
            if (little<U32>(rare_ + 8 * mid) < bucket) {
                first = mid + 1;
            } else {
                end = mid;
            }
        }
        if (first == rare_count_ || little<U32>(rare_ + 8 * first) != bucket) {
            throw std::runtime_error("missing extended seed");
        }
        return little<U32>(rare_ + 8 * first + 4);
    }

    U32 total_, count_, salt_, archives_, rare_count_;
    const Byte *seeds_, *ranks_, *overflow_, *rare_, *records_;
};
}  // namespace zenith::stream
