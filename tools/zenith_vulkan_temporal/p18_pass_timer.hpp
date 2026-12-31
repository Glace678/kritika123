// 【职责】成功启用 Vulkan 时间戳查询时，单独测量本次实际片元 draw 命令，不把主机墙钟当 GPU。
// 【上下游】只接同一自有软件 Vulkan 队列/命令缓冲；默认关闭，不改变普通输出。
// 【不变量】没有 timestampValidBits 或结果不可用就报告 null；支持计数器环绕。
// 【修改指南】此值既不是实体 GPU，也不是浏览器 Canvas2D、全帧或输入到光子时间。
#pragma once
#include <vulkan/vulkan_core.h>

#include <cmath>
#include <cstdint>
#include <iostream>
struct P18PassTimer {
    static constexpr double kMaxReasonableDrawMs = 3600000.0;
    bool requested{};
    bool valid{};
    VkDevice device{};
    VkQueryPool pool{};
    uint32_t bits{};
    float period{};
    void open(VkDevice d, VkPhysicalDevice physical, uint32_t n) {
        if (!requested) {
          return;
        }
        device = d;
        pool = VK_NULL_HANDLE;
        bits = n;
        valid = false;
        VkPhysicalDeviceProperties props{};
        vkGetPhysicalDeviceProperties(physical, &props);
        period = props.limits.timestampPeriod;
        const bool valid_bits = n > 0 && n <= 64;
        const bool valid_period = std::isfinite(period) && period > 0.0f;
        if (!device || !valid_bits || !valid_period || !props.limits.timestampComputeAndGraphics) {
          return;
        }
        VkQueryPoolCreateInfo q{VK_STRUCTURE_TYPE_QUERY_POOL_CREATE_INFO};
        q.queryType = VK_QUERY_TYPE_TIMESTAMP;
        q.queryCount = 2;
        if (vkCreateQueryPool(device, &q, nullptr, &pool) != VK_SUCCESS) {
          pool = VK_NULL_HANDLE;
          return;
        }
        valid = pool != VK_NULL_HANDLE;
    }
    void begin(VkCommandBuffer cmd) const {
        if (!valid || !pool) {
          return;
        }
        vkCmdResetQueryPool(cmd, pool, 0, 2);
        vkCmdWriteTimestamp(cmd, VK_PIPELINE_STAGE_TOP_OF_PIPE_BIT, pool, 0);
    }
    void end(VkCommandBuffer cmd) const {
        if (valid && pool) {
          vkCmdWriteTimestamp(cmd, VK_PIPELINE_STAGE_BOTTOM_OF_PIPE_BIT, pool, 1);
        }
    }
    void print_draw_ms(const uint64_t v[2]) const {
        if (bits == 0 || bits > 64 || (bits == 64 && v[1] < v[0])) {
          std::cout << ",\"draw_ms\":null}\n";
          return;
        }
        uint64_t mask = ~uint64_t{0};
        if (bits < 64) {
          mask = (uint64_t{1} << bits) - 1;
        }
        const uint64_t delta = (v[1] - v[0]) & mask;
        const double draw_ms = static_cast<double>(delta) * static_cast<double>(period) / 1e6;
        if (!std::isfinite(draw_ms) || draw_ms < 0.0 || draw_ms > kMaxReasonableDrawMs) {
          std::cout << ",\"draw_ms\":null}\n";
          return;
        }
        std::cout << ",\"draw_ms\":" << draw_ms << "}\n";
    }
    void print() const {
        if (!requested) {
          return;
        }
        std::cout << "{\"source\":\"software_vulkan_fragment_draw_only\",\"timestamp_valid_bits\":"
                  << bits << ",\"period_ns\":";
        if (std::isfinite(period)) {
          std::cout << period;
        } else {
          std::cout << "null";
        }
        if (!valid || !pool || device == VK_NULL_HANDLE) {
          std::cout << ",\"draw_ms\":null}\n";
          return;
        }
        uint64_t v[2]{};
        const VkResult status = vkGetQueryPoolResults(
            device, pool, 0, 2, sizeof(v), v, sizeof(uint64_t),
            VK_QUERY_RESULT_64_BIT | VK_QUERY_RESULT_WAIT_BIT);
        if (status == VK_ERROR_DEVICE_LOST) {
          std::cerr << "P18PassTimer: VK_ERROR_DEVICE_LOST while reading timestamp query\n";
          std::cout << ",\"error\":\"VK_ERROR_DEVICE_LOST\",\"draw_ms\":null}\n";
          return;
        }
        if (status != VK_SUCCESS) {
          std::cout << ",\"draw_ms\":null}\n";
          return;
        }
        print_draw_ms(v);
    }
    void close() {
        if (device != VK_NULL_HANDLE && pool != VK_NULL_HANDLE) {
          vkDestroyQueryPool(device, pool, nullptr);
        }
        pool = VK_NULL_HANDLE;
        valid = false;
    }
};
