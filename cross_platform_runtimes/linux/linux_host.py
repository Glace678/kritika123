# 【模块职责】从本机标准诊断工具的退出码和输出中提取 Linux 图形、显示与音频条件。
# 【上游入口与下游输出】供 doctor 和 play 使用。只保留能力判断，不保存设备名、驱动标识或用户目录。
# 【线程模型与不变量】单次探测、限时运行。没有正面证据时只能报不可用，不能据 64 位探测承诺 32 位成功。
# 【安全修改指南（供人类与轻量 AI 阅读）】不能连接用户指定的远程服务；保持只查本进程所属本地音频套接字。

from dataclasses import asdict, dataclass
import json
from pathlib import Path
import os
import re
import shutil
import stat
import subprocess

VULKAN_ICD_DIRS = (Path("/usr/share/vulkan/icd.d"), Path("/etc/vulkan/icd.d"))
LDCONFIG_PATH = "/usr/sbin:/sbin:/usr/bin:/bin"


@dataclass(frozen=True)
class Lib32Graphics:
    libvulkan: bool = False
    libgl: bool = False


@dataclass(frozen=True)
class Host:
    display: str
    wine: bool
    vulkan13_device: bool
    gl33_device: bool
    pulse_service: str
    pulse_hz: int
    wine_version: str = ""
    wine_arch: str = "none"
    wineserver: bool = False
    vulkan_icd_present: bool = False
    lib32_graphics: Lib32Graphics = Lib32Graphics()

    def report(self):
        return dict(probes=asdict(self), remediation=build_remediation(self),
                    complete_hardware_check=False, verified_win32_rendering=False,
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


def wine_version_text(text):
    match = re.search(r"\bwine-[0-9A-Za-z._+-]+", text)
    return match.group(0) if match else ""


def wine_capability(has_wine, has_wine64):
    if has_wine and has_wine64:
        return "wow64"
    if has_wine:
        return "x86"
    if has_wine64:
        return "x86_64-only"
    return "none"


def _valid_icd_file(path):
    try:
        if not path.is_file() or path.stat().st_size > 1 << 20:
            return False
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError):
        return False
    if not isinstance(payload, dict):
        return False
    icd = payload.get("ICD")
    return isinstance(icd, dict) and isinstance(icd.get("library_path"), str) and bool(icd["library_path"].strip())


def vulkan_icd_present(directories=VULKAN_ICD_DIRS):
    for directory in directories:
        try:
            entries = list(directory.iterdir()) if directory.is_dir() else []
        except OSError:
            continue
        for entry in entries:
            if entry.suffix.casefold() == ".json" and _valid_icd_file(entry):
                return True
    return False


def _is_32bit_ldconfig_entry(flags, target_path):
    lowered_flags = flags.casefold()
    if any(token in lowered_flags for token in ("x86-64", "64bit", "aarch64")):
        return False
    if "x86" in lowered_flags or "i386" in lowered_flags:
        return True
    lowered_path = target_path.casefold()
    return "libc6" in lowered_flags and any(tag in lowered_path for tag in ("i386", "i686", "/lib32/"))


def lib32_graphics_libs(text):
    has_vulkan = False
    has_gl = False
    pattern = re.compile(r"^\s*(libvulkan\.so\.1|libGL\.so\.1)\s+\(([^)]+)\)\s*=>\s*(.+)$")
    for line in text.splitlines():
        match = pattern.match(line)
        if not match or not _is_32bit_ldconfig_entry(match.group(2), match.group(3)):
            continue
        if match.group(1) == "libvulkan.so.1":
            has_vulkan = True
        else:
            has_gl = True
    return Lib32Graphics(libvulkan=has_vulkan, libgl=has_gl)


REMEDIATION_RULES = {
    "display": (
        "local X11/Wayland display session not confirmed",
        ('echo "$DISPLAY" "$WAYLAND_DISPLAY"', 'loginctl show-session "$XDG_SESSION_ID" -p Type'),
    ),
    "wine": (
        "32-bit Wine/WoW64 runtime (wine + wineserver) is incomplete or missing",
        (
            "sudo dpkg --add-architecture i386 && sudo apt update && sudo apt install wine wine32 wine64",
            "sudo pacman -S wine",
        ),
    ),
    "vulkan_icd": (
        "no valid Vulkan ICD JSON manifest found in /usr/share/vulkan/icd.d or /etc/vulkan/icd.d",
        (
            "sudo apt install mesa-vulkan-drivers mesa-vulkan-drivers:i386 vulkan-tools",
            "ls -la /usr/share/vulkan/icd.d /etc/vulkan/icd.d",
        ),
    ),
    "vulkan13": (
        "hardware Vulkan 1.3 GPU was not observed",
        ("vulkaninfo --summary", "sudo apt install vulkan-tools mesa-vulkan-drivers"),
    ),
    "opengl33": (
        "hardware OpenGL 3.3+ direct rendering was not observed",
        ("glxinfo -B", "sudo apt install mesa-utils libgl1-mesa-dri libgl1-mesa-dri:i386"),
    ),
    "lib32_graphics": (
        "32-bit libvulkan.so.1 and/or libGL.so.1 not found in ldconfig cache",
        (
            "sudo dpkg --add-architecture i386 && sudo apt update && sudo apt install libvulkan1:i386 libgl1:i386",
            "sudo pacman -S lib32-vulkan-icd-loader lib32-mesa",
        ),
    ),
    "audio": (
        "local PulseAudio or PipeWire-Pulse user socket was not confirmed",
        ("systemctl --user start pipewire-pulse.socket", "pactl info"),
    ),
}


def build_remediation(host):
    checks = (
        ("display", host.display == "none"),
        ("wine", not host.wine or host.wine_arch in ("none", "x86_64-only") or not host.wineserver),
        ("vulkan_icd", not host.vulkan_icd_present),
        ("vulkan13", not host.vulkan13_device),
        ("opengl33", not host.gl33_device),
        ("lib32_graphics", not (host.lib32_graphics.libvulkan and host.lib32_graphics.libgl)),
        ("audio", host.pulse_service == "unconfirmed"),
    )
    items = []
    for code, missing in checks:
        if missing:
            reason, commands = REMEDIATION_RULES[code]
            items.append(dict(code=code, reason=reason, commands=list(commands)))
    return items


def tool(name, search_path="/usr/bin:/bin"):
    return shutil.which(name, path=search_path)


def probe(name, *arguments, search_path="/usr/bin:/bin"):
    program = tool(name, search_path=search_path)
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
    has_wine = bool(tool("wine"))
    has_wine64 = bool(tool("wine64"))
    has_wineserver = bool(tool("wineserver"))
    wine_ver = wine_version_text(probe("wine", "--version")) if has_wine else ""
    arch = wine_capability(has_wine, has_wine64)
    icd = vulkan_icd_present()
    lib32 = lib32_graphics_libs(probe("ldconfig", "-p", search_path=LDCONFIG_PATH))
    return Host(graphics, has_wine, vk, gl, *audio, wine_version=wine_ver, wine_arch=arch,
                wineserver=has_wineserver, vulkan_icd_present=icd, lib32_graphics=lib32)
