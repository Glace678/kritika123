"""【模块职责】将小型自有浮点场送进既有五纹理/UBO 的本地软件 Vulkan 图形程序。
【上下游】指定 runner、顶点、片元、CPU ICD、纹理、32 字节常量，读回 RGBA32F。
【不变量】仅工具内预注册的片元名可执行；不附加进程、不执行任意网络输入。
【修改指南】维持旧调用字节布局；真实物理 GPU 需要另留设备证据。
"""

import os
from pathlib import Path
import subprocess

ENTRIES = {"FroxelInject", "FroxelResolve", "RadianceCascade", "RadianceCollapse", "SixWayShade", "SixWayResolve", "AccessibilityResolve"}


def draw(files, shader, entry, planes, shape, constants, tmp, key):
    import numpy as np

    width, height = shape
    pixels = width * height
    if entry not in ENTRIES or len(constants) != 32 or not 1 <= len(planes) <= 5:
        raise ValueError("unexpected authored render contract")
    raw = tmp / (key + "-input.raw")
    out = tmp / (key + "-output.raw")
    zeros = np.zeros((pixels, 4), dtype="<f4")
    with raw.open("wb") as target:
        for plane in planes:
            data = np.asarray(plane, dtype="<f4").reshape(-1, 4)
            if len(data) > pixels:
                raise ValueError("plane exceeds data atlas")
            data.tofile(target)
            zeros[: pixels - len(data)].tofile(target)
        for _ in range(5 - len(planes)):
            zeros.tofile(target)
        target.write(constants)
    args = [files["runner"], str(width), str(height), files["vertex"], shader, raw, out, entry]
    env = dict(os.environ, VK_ICD_FILENAMES=str(files["icd"]), VK_DRIVER_FILES=str(files["icd"]))
    proc = subprocess.run(args, capture_output=True, text=True, env=env, timeout=12)
    if proc.returncode:
        raise ValueError("software Vulkan pass failed: " + proc.stderr[-260:])
    result = np.fromfile(out, dtype="<f4").reshape(pixels, 4)
    if not np.isfinite(result).all():
        raise ValueError("non-finite Vulkan readback")
    return result, proc.stderr.strip()
