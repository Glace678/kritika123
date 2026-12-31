/* 【模块职责】校验输入纹理、UBO 与回读帧缓冲的有限性，阻断跨帧 NaN/Inf 反馈。
 * 【上游入口与下游输出】由 draw.cpp 在上传前与回读后调用；非有限历史触发冷启动复位或严格报错。
 * 【线程模型与不变量】单线程同步执行；仅在 TemporalMain 非严格模式下清零污染历史并置位 cameraCut。
 * 【安全修改指南】不修改着色器契约；保持正常有限输入零改写，逐比特行为不变。
 */
#pragma once

#include <cmath>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <stdexcept>
#include <string>

namespace zenith_temporal {

constexpr size_t kTextureCount = 5;
constexpr size_t kOldColorIndex = 1;
constexpr size_t kOldDepthIndex = 4;
constexpr size_t kCameraCutByteOffset = 20;
constexpr size_t kTemporalUniformFloatCount = 5;

inline bool has_non_finite(const float* data, size_t count) {
    for (size_t i = 0; i < count; ++i) {
        if (!std::isfinite(data[i])) {
            return true;
        }
    }
    return false;
}

inline void guard_inputs(void* transfer_mapped, void* uniform_mapped, size_t plane_bytes,
                         const std::string& entry, bool strict_finite) {
    const size_t plane_floats = plane_bytes / sizeof(float);
    auto* planes = static_cast<float*>(transfer_mapped);
    const bool is_temporal = (entry == "TemporalMain");
    for (size_t i = 0; i < kTextureCount; ++i) {
        float* plane = planes + i * plane_floats;
        if (!has_non_finite(plane, plane_floats)) {
            continue;
        }
        const bool is_history = (i == kOldColorIndex || i == kOldDepthIndex);
        if (strict_finite || !is_temporal || !is_history) {
            throw std::runtime_error("Non-finite input texture " + std::to_string(i));
        }
        std::memset(plane, 0, plane_bytes);
        const uint32_t cut = 1;
        std::memcpy(static_cast<char*>(uniform_mapped) + kCameraCutByteOffset, &cut, sizeof(cut));
    }
    if (is_temporal && has_non_finite(static_cast<const float*>(uniform_mapped), kTemporalUniformFloatCount)) {
        throw std::runtime_error("Non-finite uniform parameter");
    }
}

inline void guard_output(const void* output_mapped, size_t plane_bytes) {
    const auto* pixels = static_cast<const float*>(output_mapped);
    if (has_non_finite(pixels, plane_bytes / sizeof(float))) {
        throw std::runtime_error("Non-finite framebuffer output");
    }
}

struct CliOptions {
    std::string entry{"TemporalMain"};
    bool timing{};
    bool strict_finite{};
};

inline CliOptions parse_cli(int argc, char** argv) {
    const char* usage = "width height vertex.spv temporal.spv input.raw output.raw";
    if (argc < 7 || argc > 10) {
        throw std::runtime_error(usage);
    }
    CliOptions opts{};
    int flag_index = 7;
    if (argc >= 8 && std::string(argv[7]).rfind("--", 0) != 0) {
        opts.entry = argv[7];
        flag_index = 8;
    }
    for (int i = flag_index; i < argc; ++i) {
        const std::string flag = argv[i];
        if (flag == "--timing") {
            opts.timing = true;
        } else if (flag == "--strict-finite") {
            opts.strict_finite = true;
        } else {
            throw std::runtime_error(usage);
        }
    }
    return opts;
}

}  // namespace zenith_temporal
