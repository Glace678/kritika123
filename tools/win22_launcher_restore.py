"""【职责】通过用户实际 CMD 入口验证隔离安装、编辑冲突和完整还原。
【上下游】新编译的启动器、新输出目录；只在专用标记目录中写入测试文件。
【不变量】保存外来编辑，不修改游戏安装、桌面或原版资源。
【边界】仅覆盖两种明确的启动器组件，不扩大到整套客户端。
"""

from pathlib import Path
from hashlib import sha256
import ctypes as ct
from ctypes import wintypes as w
import json, shutil, subprocess, sys, time, uuid
import psutil
from argparse import ArgumentParser

args = ArgumentParser(description=__doc__)
args.add_argument("--launcher", type=Path, required=True)
args.add_argument("--output", type=Path, required=True)
options = args.parse_args()
C = Path(__file__).resolve().parent
D = options.output.resolve() / "isolated_install_test"
D.parent.mkdir(parents=True, exist_ok=False)
P = D / "package"
TARGET = D / "KritikaSettingsTools"
FILES = ("KritikaLauncher.exe", "画面设置.cmd")
OUT = D.parent / "roundtrip.json"


def tree():
    return {
        p.relative_to(D).as_posix(): None if p.is_dir() else sha256(p.read_bytes()).hexdigest()
        for p in D.rglob("*")
    }


def run(name, args):
    p = subprocess.run(["cmd.exe", "/d", "/c", C / name, *args], capture_output=True, timeout=15)
    return p.returncode, p.stdout.decode("ascii", "replace").strip()


def smoke():
    paths = {p.pid for p in psutil.process_iter()}
    r = subprocess.run(
        ["cmd.exe", "/d", "/c", TARGET / FILES[1]],
        cwd=TARGET,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=10,
    )
    assert r.returncode == 0
    own = None
    for _ in range(60):
        for p in psutil.process_iter(["name", "exe", "cmdline"]):
            if p.pid in paths or not p.info["exe"] or p.info["name"] != "KritikaLauncher.exe":
                continue
            if Path(p.info["exe"]).resolve() == (TARGET / FILES[0]).resolve() and "--settings" in (
                p.info["cmdline"] or []
            ):
                own = p
                break
        if own:
            break
        time.sleep(0.15)
    if not own:
        raise RuntimeError("Installed launcher not running")
    u = ct.windll.user32
    cb = ct.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
    for _ in range(60):
        found = []

        def take(h, _):
            pid = w.DWORD()
            u.GetWindowThreadProcessId(h, ct.byref(pid))
            if pid.value == own.pid and u.IsWindowVisible(h):
                v = ct.create_unicode_buffer(240)
                u.GetWindowTextW(h, v, len(v))
                if "画面" in v.value:
                    found.append((h, v.value))
            return True

        u.EnumWindows(cb(take), 0)
        if found:
            break
        time.sleep(0.15)
    if not found:
        raise RuntimeError("Installed UI not verified")
    for h, _ in found:
        u.PostMessageW(h, 0x0010, 0, 0)
    own.wait(timeout=8)
    return [name for _, name in found]


def main():
    D.mkdir(exist_ok=False)
    P.mkdir()
    (D / "P22-ISOLATED-MARKER").write_bytes(
        ("Phase22 isolated launcher rehearsal " + uuid.uuid4().hex + "\n").encode()
    )
    shutil.copyfile(options.launcher, P / FILES[0])
    shutil.copyfile(C.parent / "kritika_test" / FILES[1], P / FILES[1])
    (D / "untouched-player-setting.txt").write_text(
        "owner marker; not an original game setting\n", encoding="ascii"
    )
    entries = {
        n: {"sha256": sha256((P / n).read_bytes()).hexdigest(), "bytes": (P / n).stat().st_size}
        for n in FILES
    }
    m = P / "launcher-manifest.json"
    m.write_text(json.dumps(entries, ensure_ascii=False, sort_keys=True), encoding="utf8")
    pin = sha256(m.read_bytes()).hexdigest()
    initial = tree()
    result = {
        "scope": "Windows CMD, project-built launcher and actual native settings only. No full-game modification.",
        "manifest_sha256": pin,
        "package": entries,
    }
    rc, _ = run("install-p22-launcher.cmd", ["preview", D, pin])
    assert rc == 0 and tree() == initial
    result["preview_zero_writes"] = True
    rc, _ = run("install-p22-launcher.cmd", ["install", D, pin])
    assert rc == 0 and all((P / n).read_bytes() == (TARGET / n).read_bytes() for n in FILES)
    result["installed_copies_equal"] = True
    result["installed_window_titles"] = smoke()
    file = TARGET / FILES[1]
    prev = file.read_bytes()
    file.write_bytes(prev + b"\r\n:: owner edited\r\n")
    changed = tree()
    rc, _ = run("restore-p22-launcher.cmd", [D, pin])
    assert rc == 2 and tree() == changed
    result["user_edit_refused_without_writes"] = True
    # Only the fixture author restores its deliberate test edit. The rollback never repairs it itself.
    file.write_bytes(prev)
    start = time.perf_counter_ns()
    rc, _ = run("restore-p22-launcher.cmd", [D, pin])
    assert rc == 0 and tree() == initial
    result["restore_to_verified_ms"] = (time.perf_counter_ns() - start) / 1e6
    result["entire_tree_restored"] = True
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf8")
    print(result)


if __name__ == "__main__":
    main()
