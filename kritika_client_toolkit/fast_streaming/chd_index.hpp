// 【模块职责】在只读映射上执行常数有界的 CHD 地址寻址；只返回定位记录。
// 【上游入口与下游输出】调用方先核验索引摘要，传入规范路径；未知键不命中，冲突和未核验内容禁止加载。
// 【线程模型与不变量】仅支持小端主机；首轮核验所有页秩，查找最多扫同一个 64 桶块。
// 【安全修改指南（供人类与轻量 AI 阅读）】修改槽编码需同步 Python 索引和全域独立复算，禁止隐藏非定位开销。
#pragma once
#include "chd_hash.hpp"
#include "chd_map.hpp"

namespace zenith::stream {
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
        return flags == 1 && codec <= 1 && decoded <= (128u << 20);
    }
};
static_assert(sizeof(Record) == 32);
static_assert(offsetof(Record, checksum) == 28);

class Index {
public:
    explicit Index(const Mapping& mapping) {
        const Byte* data = mapping.bytes();
        const U32 host = 1;
        if (std::memcmp(data, "ZCHD14\0\2", 8) || *reinterpret_cast<const Byte*>(&host) != 1) {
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
        if (slots + total_ * sizeof(Record) != mapping.size()) {
            throw std::runtime_error("index length mismatch");
        }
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
    void validate(U32 exceptions) const {
        U32 rank = 0;
        for (U32 i = 0; i < count_; ++i) {
            if (i % 64 == 0 && little<U32>(ranks_ + (i / 64) * 4) != rank) {
                throw std::runtime_error("invalid bucket rank");
            }
            rank += seeds_[i] >= 224;
        }
        if (rank != exceptions) {
            throw std::runtime_error("bad overflow table");
        }
        for (U32 i = 0; i < total_; ++i) {
            Record row = little<Record>(records_ + i * sizeof(Record));
            if (slot(row.key) != i || (row.codec != 255 && row.archive >= archives_)) {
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
