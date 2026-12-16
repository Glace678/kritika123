// 【模块职责】通过生产空间化入口导出三阶 16 个实球谐分量和双耳四抽头，供独立球面积分对账。
// 【上游入口与下游输出】标准输入每行前、左、上分量，标准输出为十进制文本，不写入游戏或宿主流。
// 【线程模型与不变量】单线程读取单位向量，坐标不合法时退出失败；不使用拟合表或结果常量。
// 【安全修改指南（供人类与轻量 AI 阅读）】与生产代码共用头文件。更改列序须同步核查 Python 独立数学解算。

#include "../zenith/audio/spatial.hpp"

#include <iomanip>
#include <iostream>
#include <limits>

namespace {

template <typename Values>
void print_all(const Values& values) {
    for (const auto value : values) {
        std::cout << value << ' ';
    }
}

bool emit(const zenith::audio::Head& head, zenith::audio::Unit n) {
    const double norm = std::hypot(n.front, n.left, n.up);
    if (!std::isfinite(norm) || std::abs(norm - 1.0) > 1e-12) {
        return false;
    }
    zenith::audio::Spatial coefficients{};
    if (!head.configure(coefficients, n, 1.0, 0.0)) {
        return false;
    }
    print_all(zenith::audio::harmonics(n));
    print_all(coefficients.left);
    print_all(coefficients.right);
    std::cout << coefficients.lead << '\n';
    return std::cout.good();
}

}

int main() {
    std::ios::sync_with_stdio(false);
    std::cin.tie(nullptr);
    std::cout << std::setprecision(std::numeric_limits<double>::max_digits10);
    zenith::audio::Head head;
    zenith::audio::Unit direction{};
    unsigned count = 0;
    while (std::cin >> direction.front) {
        if (!(std::cin >> direction.left >> direction.up) || !emit(head, direction)) {
            return 2;
        }
        ++count;
    }
    std::cout.flush();
    if (!std::cin.eof() || !std::cout.good() || !count) {
        return 3;
    }
    return 0;
}
