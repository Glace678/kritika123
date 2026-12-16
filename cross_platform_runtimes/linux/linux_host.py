# 【模块职责】从本机标准诊断工具的退出码和输出中提取 Linux 图形、显示与音频条件。
# 【上游入口与下游输出】供 doctor 和 play 使用。只保留能力判断，不保存设备名、驱动标识或用户目录。
# 【线程模型与不变量】单次探测、限时运行。没有正面证据时只能报不可用，不能据 64 位探测承诺 32 位成功。
# 【安全修改指南（供人类与轻量 AI 阅读）】不能连接用户指定的远程服务；保持只查本进程所属本地音频套接字。

from dataclasses import asdict, dataclass
from pathlib import Path
import os
import re
import shutil
import stat
import subprocess


@dataclass(frozen=True)
class Host:
    display: str
    wine: bool
    vulkan13_device: bool
    gl33_device: bool
    pulse_service: str
    pulse_hz: int

    def report(self):
        return dict(probes=asdict(self), complete_hardware_check=False, verified_win32_rendering=False,
                    actual_output_latency_ms=None, formal_acceptance=False)


def api_version(text, name):
    match = re.search(name + r"\s*(\d+)\.(\d+)", text, re.IGNORECASE)
    if match:
        return tuple(int(num) for num in match.groups())
    return (0, 0)


def vulkan(text):
    # 不把加载器版本当成显卡版本，也不能拼接两个适配器各自的证据。
    blocks = re.split(r"^\s*GPU[0-9]+\s*:\s*$", text, flags=re.MULTILINE)
    for sample in blocks[1:]:
        if not re.search(r"deviceType\s*=\s*(?:PHYSICAL_DEVICE_TYPE_)?(?:DISCRETE|INTEGRATED)_GPU\b", sample):
            continue
        if api_version(sample, r"\bapiVersion\s*=") >= (1, 3):
            return True
    return False


def opengl(text):
    software = ("llvmpipe", "lavapipe", "softpipe", "swrast", "software rasterizer")
    if not re.search(r"direct rendering:\s*yes\b", text, re.IGNORECASE):
        return False
    if any(label in text.casefold() for label in software):
        return False
    if not re.search(r"OpenGL renderer string:\s*\S", text):
        return False
    return api_version(text, "OpenGL version string:") >= (3, 3)


def pulse(text):
    server = re.search(r"^Server Name:\s*(.+)$", text, re.MULTILINE)
    rate = re.search(r"^Default Sample Specification:.*?\b(\d{4,6})Hz\b", text, re.MULTILINE)
    if not (server and rate):
        return "unconfirmed", 0
    label = server.group(1).casefold()
    if "pipewire" in label:
        return "pipewire-pulse", int(rate[1])
    if "pulseaudio" in label:
        return "pulseaudio", int(rate[1])
    return "unconfirmed", 0


def tool(name):
    return shutil.which(name, path="/usr/bin:/bin")


def probe(name, *arguments):
    program = tool(name)
    if not program:
        return ""
    try:
        result = subprocess.run([program, *arguments], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, timeout=12, check=False,
                                env=dict(os.environ, LANG="C", LC_ALL="C"))
    except (OSError, subprocess.TimeoutExpired):
        return ""
    if result.returncode or len(result.stdout) > 2 << 20:
        return ""
    return result.stdout.decode("utf-8", errors="replace")


def local_socket():
    name = os.environ.get("XDG_RUNTIME_DIR")
    if not name or not Path(name).is_absolute():
        return None
    root = Path(name)
    node = root / "pulse/native"
    try:
        if root.resolve(strict=True) != root or node.resolve(strict=True) != node:
            return None
        safe = root.stat().st_uid == os.getuid() and not root.stat().st_mode & 0o077
        if safe and node.stat().st_uid == os.getuid() and stat.S_ISSOCK(node.stat().st_mode):
            return "unix:" + str(node)
    except (OSError, RuntimeError):
        return None
    return None


def display_kind():
    x11 = os.environ.get("DISPLAY", "")
    wayland = os.environ.get("WAYLAND_DISPLAY", "")
    if x11 and not re.fullmatch(r"(?:unix/)?:[0-9]+(?:\.[0-9]+)?", x11):
        return "none"
    if wayland and not re.fullmatch(r"wayland-[0-9]+", wayland):
        return "none"
    if wayland:
        if os.environ.get("DISPLAY"):
            return "Wayland and X11"
        return "Wayland"
    if os.environ.get("DISPLAY"):
        return "X11"
    return "none"


def detect():
    node = local_socket()
    audio = ("unconfirmed", 0)
    if node:
        audio = pulse(probe("pactl", "--server=" + node, "info"))
    graphics = display_kind()
    vk = gl = False
    if graphics != "none":
        vk = vulkan(probe("vulkaninfo", "--summary"))
        if "X11" in graphics:
            gl = opengl(probe("glxinfo", "-B"))
    return Host(graphics, bool(tool("wine")), vk, gl, *audio)
