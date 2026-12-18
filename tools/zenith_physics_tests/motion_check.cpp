// 【模块职责】用独立多项式、连续时间解析解和平行输运恒等式复核三类原生算子，区分几何转弯和轴向扭转。
// 【上游入口与下游输出】经正式 C 桥运行一万组打断、相机和非平面 S 形轨迹，输出最大误差及反例。
// 【线程模型与不变量】不直接调生产数学类；每一组单独初始化，所有异常立即定位，不以均值掩饰越界。
// 【安全修改指南（供人类与轻量 AI 阅读）】保留极端速率、零窗口、显式欧拉、重复点和反向尖点。
#include "zenith_bridge.h"
#include <algorithm>
#include <array>
#include <cmath>
#include <cstdlib>
#include <iomanip>
#include <iostream>
#include <numbers>
#include <random>

namespace
{
unsigned current = 0;
constexpr double pi = std::numbers::pi;

void require(bool ok, const char *reason)
{
    if (!ok)
    {
        std::cerr << "seed " << current << " " << reason << "\n";
        std::exit(2);
    }
}

double draw(std::mt19937_64 &random, double low, double high)
{
    return std::uniform_real_distribution<double>(low, high)(random);
}

long double polynomial(long double value, long double speed, long double halfAcceleration, long double t)
{
    const long double a = -6 * value - 3 * speed - halfAcceleration;
    const long double b = 15 * value + 8 * speed + 3 * halfAcceleration;
    const long double c = -10 * value - 6 * speed - 3 * halfAcceleration;
    return value + t * (speed + t * (halfAcceleration + t * (c + t * (b + t * a))));
}

void plateau()
{
    constexpr double x0 = 2.7543267631584749;
    constexpr double v0 = -304.68186509538947;
    constexpr double window = .10848010644661718;
    double out[4]{};
    require(kpu_blend(x0, v0, window, 0, out), "plateau setup");
    const double middle = .4 * out[3];
    double previous = x0;
    for (double point : {std::nextafter(middle, 0.), middle, std::nextafter(middle, window)})
    {
        require(kpu_blend(x0, v0, window, point, out), "plateau sample");
        require(out[0] >= 0 && out[0] <= previous && out[1] <= 0, "plateau rounded upward");
        previous = out[0];
    }
}

void blends()
{
    double peak = 0;
    double terminal = 0;
    int counterexamples = 0;
    int shortened = 0;
    int fixed = 0;
    for (current = 1; current <= 10000; ++current)
    {
        std::mt19937_64 random(current);
        const double start = draw(random, .002, pi);
        const double window = draw(random, .08, .11);
        const double speed = -draw(random, 0, current <= 1000 ? 7.99 : 14.) * start / window;
        double out[4];
        require(kpu_blend(start, speed, window, 0, out), "blend creation");
        require(out[0] == start && std::abs(out[1] - speed) < 1.e-12, "lost initial jet");
        const double duration = out[3];
        shortened += duration < window;
        fixed += duration == window;
        const long double v = speed * duration;
        const long double h = .5 * out[2] * duration * duration;
        double previous = start;
        bool negative = false;
        for (int j = 0; j <= 256; ++j)
        {
            const double t = j / 256.;
            require(kpu_blend(start, speed, window, t * duration, out), "sample");
            require(out[0] >= 0 && out[0] <= previous && out[1] <= 1.e-12, "overshoot");
            previous = out[0];
            peak = std::max(peak, std::abs(out[0] - double(polynomial(start, v, h, t))));
            negative |= polynomial(start, v, 0, t) < -1.e-10;
        }
        terminal = std::max({terminal, std::abs(out[0]), std::abs(out[1]), std::abs(out[2])});
        require(kpu_blend(start, speed, window, window, out) && out[0] == 0, "window end");
        counterexamples += negative;
    }
    require(terminal < 1.e-12 && peak < 1.e-12 && counterexamples > 0 && fixed >= 1000, "blend mismatch");
    std::cout << "\"blend\":{\"seeds\":10000,\"fixed\":" << fixed << ",\"shortened\":" << shortened;
    std::cout << ",\"terminal_error\":" << terminal << ",\"reference_error\":" << peak;
    std::cout << ",\"overshoots\":0,\"zero_acceleration_counterexamples\":" << counterexamples << "},";
}

void cameras()
{
    constexpr double decay = 38 * .58;
    const double w = std::sqrt(38 * 38 - decay * decay);
    const double time = std::atan(w / decay) / w;
    const double maximum = std::exp(-decay * time) * std::sin(w * time) / w;
    double initial[4]{};
    const double zero[4]{};
    std::cout << "\"camera\":[";
    for (int hz : {30, 60, 144, 240})
    {
        double maxPeak = 0;
        double maxTail = 0;
        double maxEnvelope = 0;
        for (current = 1; current <= 10000; ++current)
        {
            std::mt19937_64 random(current);
            for (double &value : initial)
            {
                value = draw(random, .01, 1.) * ((current & 1) ? 1 : -1);
            }
            double state[8]{}, peaks[4]{}, active = 0, tail = 0;
            for (int tick = 0; tick < hz; ++tick)
            {
                require(kpu_camera_spring(state, tick ? zero : initial, 1. / hz, peaks), "spring");
                active = std::max(active, std::abs(peaks[0]));
                tail = std::max(tail, std::abs(state[0]));
                for (int i = 0; i < 4; ++i)
                {
                    const double t = (tick + 1.) / hz;
                    const double expected = std::abs(initial[i]) * std::exp(-decay * t) / w;
                    const double actual = std::hypot(state[i], (state[i + 4] + decay * state[i]) / w);
                    maxEnvelope = std::max(maxEnvelope, std::abs(actual - expected));
                }
            }
            maxPeak = std::max(maxPeak, std::abs(active - std::abs(initial[0]) * maximum));
            maxTail = std::max(maxTail, std::abs(tail - std::abs(initial[0]) * maximum));
        }
        require(maxPeak < 1.e-12 && maxEnvelope < 1.e-12, "analytic peak or envelope");
        std::cout << (hz == 30 ? "" : ",") << "{\"hz\":" << hz << ",\"seeds\":10000";
        std::cout << ",\"continuous_peak_error\":" << maxPeak << ",\"envelope_error\":" << maxEnvelope;
        std::cout << ",\"frame_end_only_peak_error\":" << maxTail << "}";
    }
    std::cout << "],";
}

double dot(const double *a, const double *b)
{
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
}

double winding(const double *a, const double *b, const double *c)
{
    return (b[0] - a[0]) * (c[2] - a[2]) - (b[2] - a[2]) * (c[0] - a[0]);
}

struct Statistics
{
    double jump = 0;
    double orthogonal = 0;
    double transport = 0;
    double chord = 0;
    double minimumSpeed = 1.e6;

    void advance(const KpuRibbonSample &a, const KpuRibbonSample &b, double expected)
    {
        const double cosine = std::clamp(dot(a.normal, b.normal), -1., 1.);
        jump = std::max(jump, std::acos(cosine) * 180 / pi);
        orthogonal = std::max(orthogonal, std::abs(dot(a.tangent, a.normal)));
        const double ratio = dot(a.normal, b.tangent) / (1 + dot(a.tangent, b.tangent));
        double distance2 = 0;
        for (int c = 0; c < 3; ++c)
        {
            const double reference = a.normal[c] - ratio * (a.tangent[c] + b.tangent[c]);
            transport = std::max(transport, std::abs(reference - b.normal[c]));
            const double delta = b.center[c] - a.center[c];
            distance2 += delta * delta;
        }
        chord = std::max(chord, std::abs(std::sqrt(distance2) / expected - 1));
        // x 投影严格递增，非相邻四边形必在互不相交的区间；邻接四边形投影严格凸、绕序一致。
        require(std::max(a.left[0], a.right[0]) < std::min(b.left[0], b.right[0]), "slab overlap");
        require(winding(a.left, b.left, b.right) > 0 && winding(b.left, b.right, a.right) > 0, "fold");
        require(winding(b.right, a.right, a.left) > 0 && winding(a.right, a.left, b.left) > 0, "tear");
    }
};

void trails()
{
    Statistics report;
    constexpr unsigned steps = 120;
    std::array<KpuRibbonSample, steps + 1> samples;
    for (current = 1; current <= 10000; ++current)
    {
        std::mt19937_64 random(current);
        const double length = draw(random, 5., 8.);
        const double amplitude = draw(random, .4, .7);
        const double offset = draw(random, -.5, .5);
        const double up[] = {0, draw(random, -.12, .12), 1};
        double points[17 * 3];
        for (int i = 0; i <= 16; ++i)
        {
            const double t = i / 16.;
            points[3 * i] = length * t;
            points[3 * i + 1] = amplitude * std::sin(t * 2 * pi + offset);
            points[3 * i + 2] = .13 * std::sin(t * pi + offset);
        }
        require(kpu_ribbon(points, 17, up, 240, steps, .025, samples.data(), samples.size()), "ribbon");
        const double spacing = samples.back().distance / steps;
        report.minimumSpeed = std::min(report.minimumSpeed, spacing * 240);
        for (unsigned i = 1; i <= steps; ++i)
        {
            require(samples[i].time == i / 240., "presentation cadence");
            report.advance(samples[i - 1], samples[i], spacing);
        }
    }
    require(report.jump < 3.5 && report.transport < 1.e-12, "twist threshold");
    require(report.orthogonal < 1.e-12 && report.chord < .003, "frame or arclength discrepancy");
    std::cout << "\"trails\":{\"seeds\":10000,\"hz\":240,\"quads\":" << 10000 * steps;
    std::cout << ",\"jump_deg\":" << report.jump << ",\"transport_error\":" << report.transport;
    std::cout << ",\"orthogonal_error\":" << report.orthogonal << ",\"relative_chord_error\":" << report.chord;
    std::cout << ",\"min_speed\":" << report.minimumSpeed << ",\"intersections\":0}";
}

void negatives()
{
    double values[8]{};
    double kick[4]{};
    require(!kpu_blend(0, -.1, .1, 0, values), "infeasible zero");
    require(!kpu_blend(1, .1, .1, 0, values), "positive velocity");
    require(!kpu_blend(1, -.1, 0, 0, values), "empty blend window");
    require(!kpu_camera_spring(values, kick, 0, kick), "bad duration");
    require(!kpu_camera_spring(values, kick, .1, values + 1), "overlapping states");
    double line[] = {0, 0, 0, 1, 0, 0, 0, 0, 0};
    KpuRibbonSample samples[17]{};
    require(!kpu_ribbon(line, 3, kick, 240, 16, .01, samples, 17), "undefined cusp");
    require(!kpu_ribbon(line, 2, kick, 240, 16, .01, samples, 16), "short ribbon");
    require(!kpu_ribbon(line, 2, kick, 144, 16, .01, samples, 17), "unexpected legacy rate");
    line[6] = 1;
    require(kpu_ribbon(line, 3, kick, 480, 16, .01, samples, 17), "repeated control point");
}
} // namespace

int main()
{
    negatives();
    std::cout << std::setprecision(17) << "{";
    plateau();
    blends();
    cameras();
    trails();
    std::cout << "}\n";
}
