"""【模块职责】通过最小 mock Vulkan 测试桩编译并验证 p18_pass_timer.hpp 的异常边界与审计哈希。
【上游入口与下游输出】调用 g++ 编译真实 p18_pass_timer.hpp，按场景执行并校验 stdout 合法 JSON。
【线程模型与不变量】纯本地临时目录编译执行，不依赖实体 GPU 或系统 Vulkan SDK。
【安全修改指南】保持 7 类边界用例与审计清单检查，避免修改被测头文件行为契约。
"""
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

TOOL_DIR = Path(__file__).resolve().parent

MOCK_VULKAN_HEADER = r"""#pragma once
#include <cstddef>
#include <cstdint>

using VkBool32 = uint32_t;
using VkFlags = uint32_t;
using VkDeviceSize = uint64_t;
using VkDevice = void*;
using VkPhysicalDevice = void*;
using VkQueryPool = void*;
using VkCommandBuffer = void*;
using VkQueryResultFlags = VkFlags;
using VkPipelineStageFlagBits = uint32_t;

#define VK_NULL_HANDLE nullptr

enum VkResult {
    VK_SUCCESS = 0,
    VK_NOT_READY = 1,
    VK_ERROR_DEVICE_LOST = -4,
};

enum VkStructureType {
    VK_STRUCTURE_TYPE_QUERY_POOL_CREATE_INFO = 11,
};

enum VkQueryType {
    VK_QUERY_TYPE_TIMESTAMP = 2,
};

enum VkQueryResultFlagBits {
    VK_QUERY_RESULT_64_BIT = 0x00000001,
    VK_QUERY_RESULT_WAIT_BIT = 0x00000002,
};

constexpr VkPipelineStageFlagBits VK_PIPELINE_STAGE_TOP_OF_PIPE_BIT = 0x00000001;
constexpr VkPipelineStageFlagBits VK_PIPELINE_STAGE_BOTTOM_OF_PIPE_BIT = 0x00002000;

struct VkPhysicalDeviceLimits {
    float timestampPeriod;
    VkBool32 timestampComputeAndGraphics;
};

struct VkPhysicalDeviceProperties {
    VkPhysicalDeviceLimits limits;
};

struct VkQueryPoolCreateInfo {
    VkStructureType sType;
    const void* pNext;
    VkFlags flags;
    VkQueryType queryType;
    uint32_t queryCount;
    VkFlags pipelineStatistics;
};

struct VkAllocationCallbacks;

void vkGetPhysicalDeviceProperties(VkPhysicalDevice physical, VkPhysicalDeviceProperties* props);
VkResult vkCreateQueryPool(VkDevice device, const VkQueryPoolCreateInfo* info,
                           const VkAllocationCallbacks* alloc, VkQueryPool* pool);
void vkDestroyQueryPool(VkDevice device, VkQueryPool pool, const VkAllocationCallbacks* alloc);
void vkCmdResetQueryPool(VkCommandBuffer cmd, VkQueryPool pool, uint32_t first, uint32_t count);
void vkCmdWriteTimestamp(VkCommandBuffer cmd, VkPipelineStageFlagBits stage,
                         VkQueryPool pool, uint32_t query);
VkResult vkGetQueryPoolResults(VkDevice device, VkQueryPool pool, uint32_t first, uint32_t count,
                               size_t dataSize, void* pData, VkDeviceSize stride,
                               VkQueryResultFlags flags);
"""

HARNESS_CPP = r"""#include <vulkan/vulkan_core.h>
#include "p18_pass_timer.hpp"

#include <cstring>
#include <iostream>
#include <limits>
#include <string>

namespace {
struct MockState {
    float period = 1.0f;
    VkBool32 supported = 1;
    VkResult query_result = VK_SUCCESS;
    uint64_t values[2]{0, 0};
    int create_calls = 0;
    int destroy_calls = 0;
    int get_calls = 0;
    VkQueryResultFlags last_flags = 0;
} g_mock;

int g_fake_device_obj = 1;
int g_fake_physical_obj = 2;
int g_fake_pool_obj = 3;
}  // namespace

void vkGetPhysicalDeviceProperties(VkPhysicalDevice, VkPhysicalDeviceProperties* props) {
    props->limits.timestampPeriod = g_mock.period;
    props->limits.timestampComputeAndGraphics = g_mock.supported;
}

VkResult vkCreateQueryPool(VkDevice, const VkQueryPoolCreateInfo*, const VkAllocationCallbacks*,
                           VkQueryPool* pool) {
    ++g_mock.create_calls;
    *pool = &g_fake_pool_obj;
    return VK_SUCCESS;
}

void vkDestroyQueryPool(VkDevice, VkQueryPool, const VkAllocationCallbacks*) {
    ++g_mock.destroy_calls;
}

void vkCmdResetQueryPool(VkCommandBuffer, VkQueryPool, uint32_t, uint32_t) {}

void vkCmdWriteTimestamp(VkCommandBuffer, VkPipelineStageFlagBits, VkQueryPool, uint32_t) {}

VkResult vkGetQueryPoolResults(VkDevice, VkQueryPool, uint32_t, uint32_t, size_t dataSize,
                               void* pData, VkDeviceSize, VkQueryResultFlags flags) {
    ++g_mock.get_calls;
    g_mock.last_flags = flags;
    if (g_mock.query_result == VK_SUCCESS && dataSize >= sizeof(g_mock.values)) {
        std::memcpy(pData, g_mock.values, sizeof(g_mock.values));
    }
    return g_mock.query_result;
}

int main(int argc, char** argv) {
    if (argc < 2) {
        return 2;
    }
    const std::string scenario = argv[1];
    P18PassTimer timer{};
    timer.requested = true;
    uint32_t bits = 64;
    VkDevice dev = &g_fake_device_obj;
    VkPhysicalDevice phys = &g_fake_physical_obj;

    if (scenario == "nan_period") {
        g_mock.period = std::numeric_limits<float>::quiet_NaN();
    } else if (scenario == "inf_period") {
        g_mock.period = std::numeric_limits<float>::infinity();
    } else if (scenario == "not_ready") {
        g_mock.period = 10.0f;
        g_mock.query_result = VK_NOT_READY;
    } else if (scenario == "device_lost") {
        g_mock.period = 10.0f;
        g_mock.query_result = VK_ERROR_DEVICE_LOST;
    } else if (scenario == "backward_64") {
        g_mock.period = 1.0f;
        g_mock.values[0] = 2000;
        g_mock.values[1] = 1000;
    } else if (scenario == "wrap_32") {
        bits = 32;
        g_mock.period = 1000.0f;
        g_mock.values[0] = 0xFFFFFFF0ULL;
        g_mock.values[1] = 0x00000010ULL;
    } else if (scenario == "bits_gt_64") {
        bits = 65;
        g_mock.period = 1.0f;
    } else if (scenario == "normal_64") {
        g_mock.period = 10.0f;
        g_mock.values[0] = 1000;
        g_mock.values[1] = 11000;
    } else if (scenario == "overflow_draw_ms") {
        g_mock.period = 1e20f;
        g_mock.values[0] = 0;
        g_mock.values[1] = 1000;
    } else if (scenario == "close_null_device") {
        timer.device = VK_NULL_HANDLE;
        timer.pool = &g_fake_pool_obj;
        timer.close();
        std::cout << "{\"destroy_calls\":" << g_mock.destroy_calls << "}\n";
        return 0;
    } else {
        return 3;
    }

    timer.open(dev, phys, bits);
    timer.print();
    timer.close();
    std::cerr << "META create=" << g_mock.create_calls
              << " destroy=" << g_mock.destroy_calls
              << " get=" << g_mock.get_calls
              << " wait_bit=" << ((g_mock.last_flags & VK_QUERY_RESULT_WAIT_BIT) != 0 ? 1 : 0)
              << "\n";
    return 0;
}
"""


def parse_meta(stderr_text):
    meta = {}
    for line in stderr_text.splitlines():
        if line.startswith("META "):
            for item in line[5:].split():
                key, value = item.split("=", 1)
                meta[key] = int(value)
    return meta


class PassTimerHardeningTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmpdir = tempfile.TemporaryDirectory()
        root = Path(cls._tmpdir.name)
        vk_dir = root / "vulkan"
        vk_dir.mkdir()
        (vk_dir / "vulkan_core.h").write_text(MOCK_VULKAN_HEADER, encoding="utf-8")
        harness = root / "harness.cpp"
        harness.write_text(HARNESS_CPP, encoding="utf-8")
        cls.binary = root / "harness"
        subprocess.run(
            ["g++", "-std=c++17", "-Wall", "-Wextra", "-I", str(root),
             "-I", str(TOOL_DIR), str(harness), "-o", str(cls.binary)],
            check=True, capture_output=True, text=True, timeout=30,
        )

    @classmethod
    def tearDownClass(cls):
        cls._tmpdir.cleanup()

    def run_scenario(self, name):
        result = subprocess.run(
            [str(self.binary), name],
            check=True, capture_output=True, text=True, timeout=10,
        )
        payload = json.loads(result.stdout)
        return payload, result.stderr, parse_meta(result.stderr)

    def test_nan_period_outputs_valid_json_null(self):
        payload, _, meta = self.run_scenario("nan_period")
        self.assertIsNone(payload["period_ns"])
        self.assertIsNone(payload["draw_ms"])
        self.assertEqual(meta["create"], 0)
        self.assertEqual(meta["get"], 0)

    def test_inf_period_outputs_valid_json_null(self):
        payload, _, meta = self.run_scenario("inf_period")
        self.assertIsNone(payload["period_ns"])
        self.assertIsNone(payload["draw_ms"])
        self.assertEqual(meta["create"], 0)
        self.assertEqual(meta["get"], 0)

    def test_not_ready_uses_wait_bit_and_outputs_null(self):
        payload, _, meta = self.run_scenario("not_ready")
        self.assertIsNone(payload["draw_ms"])
        self.assertNotIn("error", payload)
        self.assertEqual(meta["get"], 1)
        self.assertEqual(meta["wait_bit"], 1)

    def test_device_lost_reports_explicit_error_and_warns_stderr(self):
        payload, stderr, meta = self.run_scenario("device_lost")
        self.assertEqual(payload["error"], "VK_ERROR_DEVICE_LOST")
        self.assertIsNone(payload["draw_ms"])
        self.assertIn("VK_ERROR_DEVICE_LOST", stderr)
        self.assertEqual(meta["wait_bit"], 1)

    def test_64bit_backward_timestamp_falls_back_to_null(self):
        payload, _, _ = self.run_scenario("backward_64")
        self.assertIsNone(payload["draw_ms"])

    def test_32bit_normal_wraparound_computes_exact_delta(self):
        payload, _, _ = self.run_scenario("wrap_32")
        self.assertEqual(payload["timestamp_valid_bits"], 32)
        self.assertAlmostEqual(payload["draw_ms"], 0.032, places=9)

    def test_bits_greater_than_64_rejected_safely(self):
        payload, _, meta = self.run_scenario("bits_gt_64")
        self.assertEqual(payload["timestamp_valid_bits"], 65)
        self.assertIsNone(payload["draw_ms"])
        self.assertEqual(meta["create"], 0)

    def test_normal_64bit_backward_compatible_schema(self):
        payload, _, meta = self.run_scenario("normal_64")
        self.assertEqual(
            set(payload.keys()),
            {"source", "timestamp_valid_bits", "period_ns", "draw_ms"},
        )
        self.assertEqual(payload["source"], "software_vulkan_fragment_draw_only")
        self.assertEqual(payload["timestamp_valid_bits"], 64)
        self.assertAlmostEqual(payload["period_ns"], 10.0)
        self.assertAlmostEqual(payload["draw_ms"], 0.1, places=9)
        self.assertEqual(meta["wait_bit"], 1)

    def test_overflow_draw_ms_falls_back_to_null(self):
        payload, _, _ = self.run_scenario("overflow_draw_ms")
        self.assertIsNone(payload["draw_ms"])

    def test_close_with_null_device_is_noop(self):
        payload, _, _ = self.run_scenario("close_null_device")
        self.assertEqual(payload["destroy_calls"], 0)

    def test_audit_and_ribbon_sources_include_pass_timer_header(self):
        target = "tools/zenith_vulkan_temporal/p18_pass_timer.hpp"
        audit_text = (TOOL_DIR / "audit_ribbon_history.py").read_text(encoding="utf-8")
        ribbon_text = (TOOL_DIR / "ribbon_history.py").read_text(encoding="utf-8")
        self.assertIn(f'"{target}"', audit_text)
        self.assertIn(f'"{target}"', ribbon_text)


if __name__ == "__main__":
    unittest.main()
