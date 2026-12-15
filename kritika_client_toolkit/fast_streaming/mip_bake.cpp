// 【模块职责】只从标准输入接收一张已解码且确认可按 sRGB 处理的 RGBA8 颜色图，预烘所有次级 Mip。
// 【上游入口与下游输出】p9_texture_budget_auditor 调用；标准输出按级发送 BC 负载，检验模式额外附未压缩颜色。
// 【线程模型与不变量】单进程一次输入，固定最大像素数；不碰任何文件路径，不输出原始 Mip 0，Windows 流强制二进制。
// 【安全修改指南（供人类与轻量 AI 阅读）】尺寸顺序与块形状要和 zenith_mips.py 保持一致，运行 test_zenith_mips.py 比较双精度及独立解码结果。

#include "mip_blocks.hpp"
#include <charconv>
#include <cstdio>
#include <cstring>
#include <stdexcept>
#ifdef _WIN32
#include <fcntl.h>
#include <io.h>
#endif

namespace zenith::mips {
static_assert(sizeof(Pixel) == 4);

int positive(const char* text, int limit) {
    const char* end = text + std::strlen(text);
    int number = 0;
    const auto result = std::from_chars(text, end, number);
    if (result.ec != std::errc{} || result.ptr != end || number < 1 || number > limit) {
        throw std::invalid_argument("invalid dimension or format");
    }
    return number;
}

Surface input(int width, int height) {
    const std::size_t size = std::size_t(width) * height;
    if (size > 16u * 1024u * 1024u) {
        throw std::invalid_argument("pixel budget");
    }
    std::vector<Pixel> rgba(size);
    if (std::fread(rgba.data(), sizeof(Pixel), size, stdin) != size || std::getc(stdin) != EOF) {
        throw std::invalid_argument("input length");
    }
    if (std::ferror(stdin)) {
        throw std::runtime_error("input error");
    }
    Surface image(size);
    std::transform(rgba.begin(), rgba.end(), image.begin(), associate);
    return image;
}

void output(const void* bytes, std::size_t size) {
    if (std::fwrite(bytes, 1, size, stdout) != size) {
        throw std::runtime_error("write");
    }
}

Block corners(const std::vector<Pixel>& image, int x, int y, int width, int height) {
    Block block{};
    for (int j = 0; j < 4; ++j) {
        int row = std::min(y + j, height - 1);
        for (int i = 0; i < 4; ++i) {
            int column = std::min(x + i, width - 1);
            block[4 * j + i] = image[row * width + column];
        }
    }
    return block;
}

void sendLevel(const Surface& light, int width, int height, int format, bool verify) {
    std::vector<Pixel> rgba(light.size());
    std::transform(light.begin(), light.end(), rgba.begin(), exportColor);
    Bytes encoded;
    encoded.reserve(16 * ((width + 3) / 4) * ((height + 3) / 4));
    for (int y = 0; y < height; y += 4) {
        for (int x = 0; x < width; x += 4) {
            compress(encoded, corners(rgba, x, y, width, height), format);
        }
    }
    output(encoded.data(), encoded.size());
    if (verify) {
        output(rgba.data(), rgba.size() * sizeof(Pixel));
    }
}

int run(int argc, char** argv) {
    if (argc != 4 && !(argc == 5 && std::strcmp(argv[4], "--inspect") == 0)) {
        return 2;
    }
    int width = positive(argv[1], 16384);
    int height = positive(argv[2], 16384);
    const int format = positive(argv[3], 5);
    if (format != 1 && format != 3 && format != 5) {
        return 2;
    }
    auto image = input(width, height);
    while (width > 1 || height > 1) {
        image = reduce(image, width, height);
        width = std::max(1, width / 2);
        height = std::max(1, height / 2);
        sendLevel(image, width, height, format, argc == 5);
    }
    return std::fflush(stdout) != 0;
}
}  // namespace zenith::mips

int main(int argc, char** argv) {
#ifdef _WIN32
    if (_setmode(_fileno(stdin), _O_BINARY) == -1 || _setmode(_fileno(stdout), _O_BINARY) == -1) {
        return 2;
    }
#endif
    try {
        return zenith::mips::run(argc, argv);
    } catch (const std::exception& error) {
        std::fprintf(stderr, "mip-bake: %s\n", error.what());
        return 1;
    }
}
