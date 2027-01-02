"""【模块职责】把签名确认的 Vulkan SPIR-V 派发给真实 CPU 软件 Vulkan 驱动并读回内存。
【上游入口与下游输出】显式有界字节输入和两列 float4 输出；不声称裸显卡或游戏帧执行。
【线程模型与不变量】单队列同步；主机一致性内存；所有释放依资源逆序，不留源图像。
【安全修改指南（供人类与轻量 AI 阅读）】保留有界地址、错误检查、CPU设备标识及 CPU 时间的注明。
"""

import ctypes as ct
from contextlib import ExitStack
import time

from . import vulkan_abi as vk

POINTER = vk.POINTER
UINT = vk.UINT
INT = vk.INT
WIDE = vk.WIDE


def pass_value(obj):
    return ct.cast(ct.pointer(obj), POINTER)


def bind(library, name, output, *params):
    entry = getattr(library, name)
    entry.restype = output
    entry.argtypes = params
    return entry


def ok(result, action):
    if result != 0:
        raise RuntimeError(f"{action}: VkResult {result}")


class Dispatch:
    def __init__(self, stack):
        if ct.sizeof(POINTER) != 8:
            raise ValueError("This software oracle uses the x86-64 native Vulkan ABI")
        self.close = stack
        self.lib = ct.CDLL("libvulkan.so.1")
        name = ct.create_string_buffer(b"Zenith opt-in local numeric check")
        app = vk.Application(tag=0, app=pass_value(name), api=1 << 22)
        self.instance = self.create_instance(app)
        physical = self.enum_device()
        self.device = self.open_device(physical)

    def action(self, name, output, *params):
        return bind(self.lib, name, output, *params)

    def create_instance(self, app):
        instance = POINTER()
        info = vk.InstanceInfo(tag=1, app=pass_value(app))
        result = self.action("vkCreateInstance", INT, POINTER, POINTER, POINTER)
        ok(result(ct.byref(info), None, ct.byref(instance)), "vkCreateInstance")
        destroy = self.action("vkDestroyInstance", None, POINTER, POINTER)
        self.close.callback(destroy, instance, None)
        return instance

    def enum_device(self):
        count = UINT()
        enum = self.action("vkEnumeratePhysicalDevices", INT, POINTER, POINTER, POINTER)
        ok(enum(self.instance, ct.byref(count), None), "vkEnumeratePhysicalDevices")
        if not 1 <= count.value <= 8:
            raise RuntimeError("No bounded local Vulkan ICD found")
        devices = (POINTER * count.value)()
        ok(enum(self.instance, ct.byref(count), devices), "vkEnumeratePhysicalDevices")
        properties = self.action("vkGetPhysicalDeviceProperties", None, POINTER, POINTER)
        for device in devices:
            raw = ct.create_string_buffer(2048)
            properties(device, raw)
            cpu_code = UINT.from_buffer(raw, 16).value
            name = bytes(raw[20:276]).split(b"\0", 1)[0].decode(errors="replace")
            if cpu_code == 4 and "SwiftShader" in name:
                self.renderer = name
                return device
        raise RuntimeError("Expected a software SwiftShader CPU device, not another environment")

    def open_device(self, physical):
        families = self.action("vkGetPhysicalDeviceQueueFamilyProperties", None, POINTER, POINTER, POINTER)
        count = UINT()
        families(physical, ct.byref(count), None)
        rows = (vk.QueueFamily * count.value)()
        families(physical, ct.byref(count), rows)
        indices = [index for index, entry in enumerate(rows) if entry.count and entry.flags & 2]
        if not indices:
            raise RuntimeError("No compute family in offered software device")
        self.family = indices[0]
        preference = vk.FLOAT(1.0)
        queue_info = vk.QueueInfo(tag=2, family=self.family, count=1, priorities=pass_value(preference))
        info = vk.DeviceInfo(tag=3, queues=1, queueInfos=pass_value(queue_info))
        device = POINTER()
        create = self.action("vkCreateDevice", INT, POINTER, POINTER, POINTER, POINTER)
        ok(create(physical, ct.byref(info), None, ct.byref(device)), "vkCreateDevice")
        cleanup = self.action("vkDestroyDevice", None, POINTER, POINTER)
        self.close.callback(cleanup, device, None)
        self.queue = POINTER()
        queue = self.action("vkGetDeviceQueue", None, POINTER, UINT, UINT, POINTER)
        queue(device, self.family, 0, ct.byref(self.queue))
        self.types = vk.MemoryTypes()
        properties = self.action("vkGetPhysicalDeviceMemoryProperties", None, POINTER, POINTER)
        properties(physical, ct.byref(self.types))
        return device

    def object(self, category, info):
        handle = POINTER()
        create = self.action("vkCreate" + category, INT, POINTER, POINTER, POINTER, POINTER)
        ok(create(self.device, ct.byref(info), None, ct.byref(handle)), "vkCreate" + category)
        destroy = self.action("vkDestroy" + category, None, POINTER, POINTER, POINTER)
        self.close.callback(destroy, self.device, handle, None)
        return handle

    def allocate_buffer(self, length):
        info = vk.BufferInfo(tag=12, bytes=length, usage=0x20)
        buffer = POINTER()
        create = self.action("vkCreateBuffer", INT, POINTER, POINTER, POINTER, POINTER)
        ok(create(self.device, ct.byref(info), None, ct.byref(buffer)), "vkCreateBuffer")
        needs = vk.MemoryNeeds()
        tell = self.action("vkGetBufferMemoryRequirements", None, POINTER, POINTER, POINTER)
        tell(self.device, buffer, ct.byref(needs))
        supported = [index for index in range(self.types.types) if needs.compatible & (1 << index)]
        coherent = [index for index in supported if self.types.typeTable[index].flags & 6 == 6]
        if not coherent:
            raise RuntimeError("No host-visible cache-coherent memory for numeric control")
        allocation = vk.AllocateInfo(tag=5, bytes=needs.bytes, memoryIndex=coherent[0])
        address = POINTER()
        allocate = self.action("vkAllocateMemory", INT, POINTER, POINTER, POINTER, POINTER)
        ok(allocate(self.device, ct.byref(allocation), None, ct.byref(address)), "vkAllocateMemory")
        release = self.action("vkFreeMemory", None, POINTER, POINTER, POINTER)
        self.close.callback(release, self.device, address, None)
        release = self.action("vkDestroyBuffer", None, POINTER, POINTER, POINTER)
        self.close.callback(release, self.device, buffer, None)
        pair = self.action("vkBindBufferMemory", INT, POINTER, POINTER, POINTER, WIDE)
        ok(pair(self.device, buffer, address, 0), "vkBindBufferMemory")
        mapping = POINTER()
        mapper = self.action("vkMapMemory", INT, POINTER, POINTER, WIDE, WIDE, UINT, POINTER)
        ok(mapper(self.device, address, 0, length, 0, ct.byref(mapping)), "vkMapMemory")
        self.close.callback(self.action("vkUnmapMemory", None, POINTER, POINTER), self.device, address)
        return buffer, mapping

    def pipeline(self, bytecode):
        entries = (vk.LayoutBinding * 2)(*[vk.LayoutBinding(index, 7, 1, 32, None) for index in range(2)])
        descriptor_info = vk.DescriptorLayout(tag=32, count=2, bindings=pass_value(entries))
        descriptor = self.object("DescriptorSetLayout", descriptor_info)
        layout = self.object("PipelineLayout", vk.LayoutInfo(tag=30, count=1, descriptors=pass_value(descriptor)))
        byte_memory = ct.create_string_buffer(bytecode)
        shader_info = vk.ModuleInfo(tag=16, bytes=len(bytecode), code=pass_value(byte_memory))
        shader = self.object("ShaderModule", shader_info)
        name = ct.create_string_buffer(b"OpticsMain")
        entry = vk.ShaderInfo(tag=18, stage=32, module=shader, name=pass_value(name))
        info = vk.ComputeInfo(tag=29, shader=entry, layout=layout, index=0xFFFFFFFF)
        pipeline = POINTER()
        create = self.action("vkCreateComputePipelines", INT, POINTER, POINTER, UINT, POINTER, POINTER, POINTER)
        ok(create(self.device, None, 1, ct.byref(info), None, ct.byref(pipeline)), "vkCreateComputePipelines")
        self.close.callback(self.action("vkDestroyPipeline", None, POINTER, POINTER, POINTER),
                            self.device, pipeline, None)
        return descriptor, layout, pipeline

    def set_buffers(self, layout, ranges):
        slot = vk.PoolSlot(descriptor=7, count=2)
        pool = self.object("DescriptorPool", vk.PoolInfo(tag=33, maxSets=1, sizeCount=1, sizes=pass_value(slot)))
        allocated = POINTER()
        info = vk.SetInfo(tag=34, pool=pool, count=1, layouts=pass_value(layout))
        ask = self.action("vkAllocateDescriptorSets", INT, POINTER, POINTER, POINTER)
        ok(ask(self.device, ct.byref(info), ct.byref(allocated)), "vkAllocateDescriptorSets")
        edits = []
        for index, record in enumerate(ranges):
            edit = vk.WriteSet(tag=35, target=allocated, binding=index, count=1, descriptor=7)
            edit.buffers = pass_value(record)
            edits.append(edit)
        array = (vk.WriteSet * 2)(*edits)
        write = self.action("vkUpdateDescriptorSets", None, POINTER, UINT, POINTER, UINT, POINTER)
        write(self.device, 2, array, 0, None)
        return allocated

    def command_buffer(self, layout, pipeline, descriptors, groups):
        pool = self.object("CommandPool", vk.CommandsInfo(tag=39, family=self.family))
        command = POINTER()
        info = vk.CommandInfo(tag=40, pool=pool, count=1)
        ask = self.action("vkAllocateCommandBuffers", INT, POINTER, POINTER, POINTER)
        ok(ask(self.device, ct.byref(info), ct.byref(command)), "vkAllocateCommandBuffers")
        begin = self.action("vkBeginCommandBuffer", INT, POINTER, POINTER)
        ok(begin(command, ct.byref(vk.BeginInfo(tag=42))), "vkBeginCommandBuffer")
        self.action("vkCmdBindPipeline", None, POINTER, UINT, POINTER)(command, 1, pipeline)
        use_sets = self.action("vkCmdBindDescriptorSets", None, POINTER, UINT, POINTER,
                               UINT, UINT, POINTER, UINT, POINTER)
        use_sets(command, 1, layout, 0, 1, ct.byref(descriptors), 0, None)
        launch = self.action("vkCmdDispatch", None, POINTER, UINT, UINT, UINT)
        launch(command, groups, 1, 1)
        sync = vk.MemoryBarrier(tag=46, wrote=0x40, read=0x2000)
        barrier = self.action("vkCmdPipelineBarrier", None, POINTER, UINT, UINT, UINT, UINT, POINTER,
                              UINT, POINTER, UINT, POINTER)
        barrier(command, 0x800, 0x4000, 0, 1, ct.byref(sync), 0, None, 0, None)
        ok(self.action("vkEndCommandBuffer", INT, POINTER)(command), "vkEndCommandBuffer")
        return command

    def measure(self, command, repeat):
        timings = []
        packet = vk.Submit(tag=4, commands=1, command=pass_value(command))
        submit = self.action("vkQueueSubmit", INT, POINTER, UINT, POINTER, POINTER)
        wait = self.action("vkQueueWaitIdle", INT, POINTER)
        for _ in range(repeat):
            before = time.perf_counter_ns()
            ok(submit(self.queue, 1, ct.byref(packet), None), "vkQueueSubmit")
            ok(wait(self.queue), "vkQueueWaitIdle")
            timings.append(time.perf_counter_ns() - before)
        return timings


def run(bytecode, packets, count, repeat=8):
    if not 1 <= count <= 65536 or len(packets) != count * 64 or not 1 <= repeat <= 300:
        raise ValueError("Unexpected bounded optics input/output shape")
    if not 20 <= len(bytecode) <= 1024 * 1024 or bytecode[:4] != b"\x03\x02#\x07" or len(bytecode) % 4:
        raise ValueError("Only a validated bounded SPIR-V module is accepted")
    with ExitStack() as stack:
        gpu = Dispatch(stack)
        first, upload = gpu.allocate_buffer(len(packets))
        output_size = count * 32
        second, download = gpu.allocate_buffer(output_size)
        ct.memmove(upload, packets, len(packets))
        ct.memset(download, 0, output_size)
        descriptor, layout, pipeline = gpu.pipeline(bytecode)
        sets = gpu.set_buffers(descriptor, [vk.BufferRange(first, 0, len(packets)),
                                            vk.BufferRange(second, 0, output_size)])
        command = gpu.command_buffer(layout, pipeline, sets, (count + 63) // 64)
        timings = gpu.measure(command, repeat)
        return ct.string_at(download, output_size), timings, gpu.renderer
