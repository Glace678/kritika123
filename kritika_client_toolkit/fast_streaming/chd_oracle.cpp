// 【模块职责】独立以原生路径重放全部键并分三类测量百万次随机寻址，不读取资产正文。
// 【上游入口与下游输出】读取索引和规范路径清单；输出每批墙钟纳秒、全域数量、冲突和结果摘要。
// 【线程模型与不变量】所有键必须唯一映射；负例不能返回记录。按批平均延迟不冒充单次请求 P99。
// 【安全修改指南（供人类与轻量 AI 阅读）】变更编译器参数时保留编译和每轮计时，明确区分预指纹与完整路径两类耗时。
#include "chd_index.hpp"
#include <algorithm>
#include <chrono>
#include <fstream>
#include <iostream>
#include <random>
#include <string>
#include <vector>

#ifdef _WIN32
#include <fcntl.h>
#include <io.h>
#include <process.h>
#else
#include <unistd.h>
#endif

namespace zenith::stream {
using Text = std::vector<std::string>;
using Hashes = std::vector<U64>;
using Order = std::vector<U32>;
constexpr U32 kBatch = 1024;
constexpr U32 kBlocks = 1024;

struct Domain {
    Text names;
    Hashes hashes;
    U32 conflicts = 0;
    U32 readable = 0;
};

Domain verify(const Index& index, const char* file) {
    std::ifstream input(file, std::ios::binary);
    if (!input || xxh64("abc") != 0x44bc2cf5ad770999ULL || xxh64("") != 0xef46db3751d8e999ULL) {
        throw std::runtime_error("key file or hash self-test");
    }
    Domain domain;
    std::vector<Byte> seen(index.size(), 0);
    std::string name;
    while (std::getline(input, name)) {
        if (name.empty() || name.size() > 8192 || domain.names.size() >= index.size()) {
            throw std::runtime_error("invalid key list");
        }
        U64 key = xxh64(name);
        U32 slot = index.slot(key);
        Record row{};
        if (seen[slot] || !index.lookup(name, row)) {
            throw std::runtime_error("hash mismatch or alias");
        }
        seen[slot] = 1;
        domain.conflicts += row.codec == 255;
        domain.readable += row.readable();
        domain.names.push_back(name);
        domain.hashes.push_back(key);
    }
    if (!input.eof() || domain.names.size() != index.size()) {
        throw std::runtime_error("incomplete key list");
    }
    Record row{};
    if (index.lookup("", row)) {
        throw std::runtime_error("invalid key should miss");
    }
    return domain;
}

Order make_order(U32 size, U32 seed) {
    std::mt19937_64 source(seed);
    std::uniform_int_distribution<U32> choose(0, size - 1);
    Order result(kBlocks * kBatch);
    for (U32& choice : result) {
        choice = choose(source);
    }
    return result;
}

U64 fold(const Record& row) {
    U64 location = row.offset + (U64(row.archive) << 34);
    U64 lengths = row.stored + (U64(row.decoded) << 32);
    U64 flags = row.checksum + (U64(row.codec) << 40) + (U64(row.flags) << 48);
    return row.key ^ location ^ lengths ^ flags;
}

struct Result {
    U64 digest = 0;
    Hashes batch_ns;
};

template<class Keys>
Result measure(const Index& index, const Keys& keys, const Order& plan) {
    using Clock = std::chrono::steady_clock;
    Result result;
    result.batch_ns.reserve(kBlocks);
    for (U32 start = 0; start < plan.size(); start += kBatch) {
        U64 checksum = 0;
        const auto begin = Clock::now();
        for (U32 i = start; i < start + kBatch; ++i) {
            Record row{};
            if (!index.lookup(keys[plan[i]], row)) {
                throw std::runtime_error("random key missed");
            }
            checksum += fold(row);
        }
        const auto end = Clock::now();
        result.digest = result.digest * kP5 + checksum;
        result.batch_ns.push_back(std::chrono::duration_cast<std::chrono::nanoseconds>(end - begin).count());
    }
    return result;
}

void print_samples(const char* name, const Result& samples) {
    std::cout << name << ' ' << samples.digest;
    for (U64 value : samples.batch_ns) {
        std::cout << ' ' << value;
    }
    std::cout << '\n';
}

void run(const Index& index, const Domain& domain, U32 seed) {
    const Order plan = make_order(index.size(), seed);
    auto paths = measure(index, domain.names, plan);
    auto hashed = measure(index, domain.hashes, plan);
    if (paths.digest != hashed.digest || paths.digest == 0) {
        throw std::runtime_error("inconsistent lookup");
    }
    std::cout << "slots " << index.size() << " conflicts " << domain.conflicts << " readable " << domain.readable;
    std::cout << " batch " << kBatch << " blocks " << kBlocks << " seed " << seed << '\n';
    print_samples("canonical_utf8", paths);
    print_samples("prehashed", hashed);
}
}  // namespace zenith::stream

int main(int argc, char** argv) {
#ifdef _WIN32
    _setmode(_fileno(stdout), _O_BINARY);
#endif
    if (argc != 4) {
        std::cerr << "usage: chd_oracle INDEX CANONICAL_KEYS SEED\n";
        return 2;
    }
    try {
        zenith::stream::Mapping file(argv[1]);
        zenith::stream::Index index(file);
        const auto keys = zenith::stream::verify(index, argv[2]);
        zenith::stream::run(index, keys, std::stoul(argv[3]));
        return 0;
    } catch (const std::exception& exc) {
        std::cerr << exc.what() << '\n';
        return 1;
    }
}
