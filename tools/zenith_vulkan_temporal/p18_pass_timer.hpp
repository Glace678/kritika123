// 【职责】成功启用 Vulkan 时间戳查询时，单独测量本次实际片元 draw 命令，不把主机墙钟当 GPU。
// 【上下游】只接同一自有软件 Vulkan 队列/命令缓冲；默认关闭，不改变普通输出。
// 【不变量】没有 timestampValidBits 或结果不可用就报告 null；支持计数器环绕。
// 【修改指南】此值既不是实体 GPU，也不是浏览器 Canvas2D、全帧或输入到光子时间。
#pragma once
#include <vulkan/vulkan_core.h>

#include <cstdint>
#include <iostream>
struct P18PassTimer {
    bool requested{};
    VkDevice device{};
    VkQueryPool pool{};
    uint32_t bits{};
    float period{};
    void open(VkDevice d, VkPhysicalDevice physical, uint32_t n) {
        if (!requested) {
          return;
        }
        device = d;
        bits = n;
        VkPhysicalDeviceProperties props{};
        vkGetPhysicalDeviceProperties(physical, &props);
        period = props.limits.timestampPeriod;
        if (!n || period <= 0 || !props.limits.timestampComputeAndGraphics) {
          return;
        }
        VkQueryPoolCreateInfo q{VK_STRUCTURE_TYPE_QUERY_POOL_CREATE_INFO};
        q.queryType = VK_QUERY_TYPE_TIMESTAMP;
        q.queryCount = 2;
        if (vkCreateQueryPool(device, &q, nullptr, &pool) != VK_SUCCESS) {
          pool = VK_NULL_HANDLE;
        }
    }
    void begin(VkCommandBuffer cmd) const {
        if (!pool) {
          return;
        }
        vkCmdResetQueryPool(cmd, pool, 0, 2);
        vkCmdWriteTimestamp(cmd, VK_PIPELINE_STAGE_TOP_OF_PIPE_BIT, pool, 0);
    }
    void end(VkCommandBuffer cmd) const {
        if (pool) {
          vkCmdWriteTimestamp(cmd, VK_PIPELINE_STAGE_BOTTOM_OF_PIPE_BIT, pool, 1);
        }
    }
    void print() const {
        if (!requested) {
          return;
        }
        uint64_t v[2]{};
        std::cout << "{\"source\":\"software_vulkan_fragment_draw_only\",\"timestamp_valid_bits\":"
                  << bits << ",\"period_ns\":" << period << ",\"draw_ms\":";
        if (!pool || vkGetQueryPoolResults(device, pool, 0, 2, sizeof(v), v, sizeof(uint64_t),
                                           VK_QUERY_RESULT_64_BIT) != VK_SUCCESS) {
            std::cout << "null}\n";
            return;
        }
        uint64_t mask = ~uint64_t{0};
        if (bits < 64) {
          mask = (uint64_t{1} << bits) - 1;
        }
        std::cout << double((v[1] - v[0]) & mask) * period / 1e6 << "}\n";
    }
    void close() {
        if (pool) {
          vkDestroyQueryPool(device, pool, nullptr);
        }
        pool = VK_NULL_HANDLE;
    }
};
