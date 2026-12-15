"""【模块职责】声明仅用于离线精度测试的 Vulkan 1.0 x86-64 计算 ABI 子集。
【上游入口与下游输出】按 Khronos 公共 API 的结构体布局接驱动，不执行游戏、注入或查找避险路径。
【线程模型与不变量】仅 Linux LP64，声明遵守原生对齐与指针宽度；回调和扩展全部为空。
【安全修改指南（供人类与轻量 AI 阅读）】不盲填未知布局；核对 Khronos Registry Vulkan 1.0 后再修改。
"""

import ctypes as ct

POINTER = ct.c_void_p
UINT = ct.c_uint32
INT = ct.c_int32
SIZE = ct.c_size_t
WIDE = ct.c_uint64
FLOAT = ct.c_float

SIZEOF = {"p": POINTER, "u": UINT, "n": SIZE, "q": WIDE}


def record(name, definitions, extra=None):
    scalar = dict(SIZEOF, **(extra or {}))
    fields = []
    for pair in definitions.split():
        key, form = pair.split(":")
        fields.append((key, scalar[form]))
    return type(name, (ct.Structure,), {"_fields_": fields})


Application = record("Application", "tag:u next:p app:p appVersion:u engine:p engineVersion:u api:u")
InstanceInfo = record("InstanceInfo",
                      "tag:u next:p flags:u app:p layers:u layerNames:p extensions:u extensionNames:p")
QueueInfo = record("QueueInfo", "tag:u next:p flags:u family:u count:u priorities:p")
DeviceInfo = record("DeviceInfo",
                    "tag:u next:p flags:u queues:u queueInfos:p layers:u layerNames:p ext:u exts:p features:p")
QueueFamily = record("QueueFamily", "flags:u count:u timer:u width:u height:u depth:u")
MemoryType = record("MemoryType", "flags:u heap:u")
Heap = record("Heap", "bytes:q flags:u")
MemoryTypes = record("MemoryTypes", "types:u typeTable:t heaps:u heapTable:h",
                     {"t": MemoryType * 32, "h": Heap * 16})
BufferInfo = record("BufferInfo", "tag:u next:p flags:u bytes:q usage:u mode:u families:u familyIds:p")
MemoryNeeds = record("MemoryNeeds", "bytes:q alignment:q compatible:u")
AllocateInfo = record("AllocateInfo", "tag:u next:p bytes:q memoryIndex:u")
LayoutBinding = record("LayoutBinding", "binding:u descriptor:u count:u stages:u samplers:p")
DescriptorLayout = record("DescriptorLayout", "tag:u next:p flags:u count:u bindings:p")
LayoutInfo = record("LayoutInfo", "tag:u next:p flags:u count:u descriptors:p constants:u constantRanges:p")
ModuleInfo = record("ModuleInfo", "tag:u next:p flags:u bytes:n code:p")
ShaderInfo = record("ShaderInfo", "tag:u next:p flags:u stage:u module:p name:p specialization:p")
ComputeInfo = record("ComputeInfo", "tag:u next:p flags:u shader:s layout:p previous:p index:u", {"s": ShaderInfo})
PoolSlot = record("PoolSlot", "descriptor:u count:u")
PoolInfo = record("PoolInfo", "tag:u next:p flags:u maxSets:u sizeCount:u sizes:p")
SetInfo = record("SetInfo", "tag:u next:p pool:p count:u layouts:p")
BufferRange = record("BufferRange", "buffer:p offset:q bytes:q")
WriteSet = record("WriteSet",
                  "tag:u next:p target:p binding:u first:u count:u descriptor:u images:p buffers:p views:p")
CommandsInfo = record("CommandsInfo", "tag:u next:p flags:u family:u")
CommandInfo = record("CommandInfo", "tag:u next:p pool:p level:u count:u")
BeginInfo = record("BeginInfo", "tag:u next:p flags:u inherit:p")
MemoryBarrier = record("MemoryBarrier", "tag:u next:p wrote:u read:u")
Submit = record("Submit", "tag:u next:p waits:u wait:p stages:p commands:u command:p signals:u signal:p")
