// C++20 optional, data-only FE126/SB4 scan. All fields are consumed and re-emitted, opaque payload
// retained. Build: g++ -O3 -std=c++20 -Wall -Wextra -Werror p9_sb4_hotindex.cpp -o p9_sb4_hotindex
#include <algorithm>
#include <array>
#ifdef _WIN32
#include <io.h>
#include <fcntl.h>
#endif
#include <bit>
#include <chrono>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string_view>
#include <utility>
#include <vector>

namespace
{
using U = std::uint32_t;
using Bytes = std::vector<std::uint8_t>;
constexpr U tag(std::string_view s)
{
    U hash = 0;
    for (unsigned char c : s)
    {
        hash = (hash * 31 + c % 31) % 64000000;
    }

    return hash;
}
void require(bool ok)
{
    if (!ok)
    {
        throw std::runtime_error("Invalid FE126 map or unsupported SB4 tree");
    }
}
struct Scanner
{
    const Bytes &stream;
    Bytes replay;
    std::size_t cut = 0, pos = 0;
    std::vector<std::pair<U, U>> models;
    explicit Scanner(const Bytes &b) : stream(b)
    {
        require(b.size() >= 28 && raw(0) == 0xfe126 && raw(8) == tag("ExportedMap"));
        cut = pos = raw(4);
        require(cut >= 20 && cut <= b.size() - 8);
        replay.reserve(b.size() - cut);
        visit(0, 0);
        require(pos == b.size() && replay.size() == b.size() - cut);
        require(std::equal(replay.begin(), replay.end(), b.begin() + cut));
    }
    U raw(std::size_t at) const
    {
        require(at + 4 <= stream.size());
        return U(stream[at]) | (U(stream[at + 1]) << 8u) | (U(stream[at + 2]) << 16u) |
               (U(stream[at + 3]) << 24u);
    }
    U read()
    {
        U value = raw(pos);
        pos += 4;
        for (unsigned n = 0; n < 4; n++)
        {
            replay.push_back(std::uint8_t(value >> (8 * n)));
        }

        return value;
    }
    void visit(int stage, int depth)
    {
        require(depth <= 48);
        constexpr std::array<U, 4> route = {tag("ExportedMapObject"), tag("Objects"), tag("item"),
                                            tag("Name")};
        const U fields = read();
        require(fields <= (stream.size() - pos) / 12 && fields <= 1000000);
        U single = 0, pose = 0;
        bool found = false;
        std::vector<U> passed;
        for (U i = 0; i < fields; i++)
        {
            U name = read();
            read();
            U width = read();
            require(width <= (stream.size() - pos) / 8 && width <= 1000000);
            bool keep = stage >= 0 && route.at(stage) == name;
            if (keep)
            {
                require(!found && (stage == 2 || width == 1));
                found = true;
            }
            for (U j = 0; j < width; j++)
            {
                U v = read();
                require(v >= 8 && v < cut);
                if (keep && stage == 3)
                {
                    single = v;
                }

                if (stage == 3 && name == tag("Orientation"))
                {
                    require(!pose && width == 1);
                    pose = v;
                }
            }
            for (U j = 0; j < width; j++)
            {
                U v = read();
                if (keep && stage != 3)
                {
                    passed.push_back(v);
                }
            }
        }
        if (stage == 3)
        {
            require(single && pose && std::size_t(pose) + 72 <= cut && raw(pose) == tag("float4x4"));
            U length = raw(single);
            require(length % 2 == 0 && length <= 8192 && std::size_t(single) + 4 + length <= cut);
            models.emplace_back(single + 4, length);
        }
        else if (stage >= 0 && stage != 2)
        {
            require(found);
        }

        U children = read();
        require(children <= (stream.size() - pos) / 8);
        if (!passed.empty())
        {
            require(passed.back() < children);
            for (std::size_t j = 1; j < passed.size(); j++)
            {
                require(passed[j - 1] < passed[j]);
            }
        }
        std::size_t next = 0;
        for (U j = 0; j < children; j++)
        {
            bool follow = next < passed.size() && passed[next] == j;
            if (follow)
            {
                ++next;
            }

            visit(follow ? stage + 1 : -1, depth + 1);
        }
        require(next == passed.size());
    }
};
} // namespace
int main()
{
    try
    {
#ifdef _WIN32
        _setmode(_fileno(stdin), _O_BINARY);
#endif
        Bytes data;
        std::array<char, 65536> buf{};
        while (std::cin.read(buf.data(), buf.size()) || std::cin.gcount())
        {
            require(data.size() + std::cin.gcount() <= (64u << 20));
            data.insert(data.end(), buf.begin(), buf.begin() + std::cin.gcount());
        }
        const auto begin = std::chrono::steady_clock::now();
        Scanner scan(data);
        auto us =
            std::chrono::duration_cast<std::chrono::microseconds>(std::chrono::steady_clock::now() - begin);
        std::cout << us.count() << '\n';
        for (auto [start, size] : scan.models)
        {
            std::cout << start << ' ' << size << '\n';
        }
    }
    catch (const std::exception &e)
    {
        std::cerr << e.what() << '\n';
        return 2;
    }
}
