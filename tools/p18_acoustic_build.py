"""【模块职责】一次矩阵构建自有单声源 Linux 与 Win32／Win64 声学库，另链接本机证据宿主。
【上下游】接受普通编译器、指定的私有 MinGW 根和新输出；保留真实产物 SHA 和 PE/ELF 观察。
【不变量】依次每次一个翻译单元，不装入游戏进程，不发布历史安装器；Windows 是交叉构建。
【修改指南】32 位要检查新接口装饰及 PE 导出，不以构建成功推断设备播放。
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "zenith/audio/callback.cpp"
COMMON = ["-std=c++20", "-O3", "-fno-exceptions", "-fno-rtti", "-ffp-contract=off"]


def call(cmd):
    return subprocess.check_output([str(x) for x in cmd], stderr=subprocess.STDOUT, text=True)


def binary(file):
    return {
        "name": file.name,
        "bytes": file.stat().st_size,
        "sha256": hashlib.sha256(file.read_bytes()).hexdigest(),
    }


def linux(out):
    obj = out / "audio-linux.o"
    call(["g++", *COMMON, "-fPIC", "-fvisibility=hidden", "-c", SRC, "-o", obj])
    lib = out / "libzenith_audio_mixer.so"
    call(["g++", "-shared", obj, "-o", lib])
    wraps = "-Wl,--wrap=malloc,--wrap=calloc,--wrap=realloc,--wrap=_Znwm,--wrap=_Znam"
    host = out / "p18-audio-host"
    call(["g++", *COMMON, "-fno-builtin", ROOT / "tools/p18_acoustic_host.cpp", obj, wraps, "-o", host])
    export = sorted(
        x.split()[-1] for x in call(["nm", "-D", "--defined-only", lib]).splitlines() if " kz_" in x
    )
    return dict(
        binary(lib), exports=export, host=binary(host), compiler=call(["g++", "-dumpfullversion"]).strip()
    )


def windows(out, tool, target, small):
    base = tool / "usr/bin"
    cxx = base / (target + "-g++-posix")
    archive = out / ("zenith_audio_mixer_x86.dll" if small else "zenith_audio_mixer.dll")
    cmd = [
        cxx,
        *COMMON,
        "-static",
        "-shared",
        "-Wl,--enable-stdcall-fixup",
        "-Wl,--no-insert-timestamp",
        SRC,
        ROOT / "zenith/audio/mixer.def",
        "-o",
        archive,
    ]
    try:
        call(cmd)
    except subprocess.CalledProcessError as error:
        raise RuntimeError(error.output[-1200:]) from error
    return inspect_windows(archive, base, target, small, cxx)


def inspect_windows(archive, base, target, small, cxx):
    hdr = call([base / (target + "-objdump"), "-p", archive])
    names = sorted(set(re.findall(r"\bkz_[a-z0-9_]+(?=\s|$)", hdr)))
    decorations = {}
    if small:
        syms = call([base / (target + "-nm"), archive])
        decorations = {a: int(b) for a, b in re.findall(r"\b_(kz_p18_[a-z]+)@(\d+)\b", syms)}
        if decorations != {"kz_p18_mesh": 16, "kz_p18_scene": 28, "kz_p18_intensity": 8, "kz_p18_read": 8}:
            raise ValueError("Win32 stdcall decoration changed")
    return dict(
        binary(archive),
        exports=names,
        decorations=decorations,
        compiler=call([cxx, "-dumpfullversion"]).strip(),
    )


WINDOWS_COMMON = {
    "kz_start",
    "kz_scene",
    "kz_attach",
    "kz_accent",
    "kz_strike",
    "kz_read",
    "kz_stop",
    "kz_pcm",
    "kz_p18_mesh",
    "kz_p18_scene",
    "kz_p18_intensity",
    "kz_p18_read",
}
LEGACY_ELF_ONLY = {"kz_start_pair", "kz_start_reflection", "kz_strike_at", "kz_reflect_at"}


def check_exports(a, b, c):
    if set(a["exports"]) != WINDOWS_COMMON | LEGACY_ELF_ONLY or set(b["exports"]) != WINDOWS_COMMON:
        raise ValueError("ELF or PE exports differ from the explicit baseline plus P18")
    if b["exports"] != c["exports"]:
        raise ValueError("the two Windows exports differ")


def inspect_existing(tool, out):
    base = tool / "usr/bin"
    lib = out / "libzenith_audio_mixer.so"
    host = out / "p18-audio-host"
    exp = sorted(
        x.split()[-1] for x in call(["nm", "-D", "--defined-only", lib]).splitlines() if " kz_" in x
    )
    a = dict(
        binary(lib), exports=exp, host=binary(host), compiler=call(["g++", "-dumpfullversion"]).strip()
    )
    b = inspect_windows(
        out / "zenith_audio_mixer_x86.dll",
        base,
        "i686-w64-mingw32",
        True,
        base / "i686-w64-mingw32-g++-posix",
    )
    c = inspect_windows(
        out / "zenith_audio_mixer.dll",
        base,
        "x86_64-w64-mingw32",
        False,
        base / "x86_64-w64-mingw32-g++-posix",
    )
    check_exports(a, b, c)
    r = {
        "elf": a,
        "pe32": b,
        "pe64": c,
        "seconds": None,
        "first_binary_last_binary_mtime_seconds": round(
            max(x.stat().st_mtime for x in out.glob("*.dll")) - lib.stat().st_mtime, 4
        ),
        "audit": (
            "First check assumed equal platform exports. "
            "Four prior ELF-only symbols were confirmed in the baseline, then rechecked without recompilation."
        ),
    }
    (out / "build.json").write_text(json.dumps(r, indent=2) + "\n")
    return r


def build(tool, out):
    start = perf_counter()
    out.mkdir()
    a = linux(out)
    b = windows(out, tool, "i686-w64-mingw32", True)
    c = windows(out, tool, "x86_64-w64-mingw32", False)
    check_exports(a, b, c)
    r = {"elf": a, "pe32": b, "pe64": c, "seconds": round(perf_counter() - start, 4)}
    (out / "build.json").write_text(json.dumps(r, indent=2) + "\n")
    return r


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--mingw-sysroot", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--inspect-existing", action="store_true")
    a = p.parse_args()
    entry = inspect_existing if a.inspect_existing else build
    print(json.dumps(entry(a.mingw_sysroot.resolve(), a.output.resolve())))
