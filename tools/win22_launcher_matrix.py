"""【职责】通过真实 WinForms HWND 测试保存、重开和取消。
【上下游】要求项目已编译的启动器与新目录，只生成本次自己的最小 XML 和设置副本。
【不变量】消息仅发给已验证属于子进程的设置窗口，不操作其他桌面应用。
【边界】证明实际 UI 对当前/合成完整音量结构的存储行为，不代替原游戏应用设置。
"""

from pathlib import Path
import ctypes as ct, json, hashlib, shutil, time, subprocess, sys
from ctypes import wintypes as w
from xml.etree import ElementTree as ET
from argparse import ArgumentParser

parser = ArgumentParser(description=__doc__)
parser.add_argument("--launcher", type=Path, required=True)
parser.add_argument("--output", type=Path, required=True)
parser.add_argument("--audio", action="store_true")
parser.add_argument("--background-20", action="store_true", help="Round-trip the shipped desktop cap.")
args = parser.parse_args()
root = args.output.resolve()
root.mkdir(parents=True, exist_ok=False)
mode = "with-authored-audio" if args.audio else "source-shape"
shutil.copy2(args.launcher, root / "KritikaLauncher.exe")
base = ET.Element("allm", version="(0,0)")
option = ET.SubElement(base, "Option", type="Option", version="(1,0)")
audio = ET.SubElement(option, "Audio", type="AudioOption", version="(1,0)")
if args.audio:
    volume = ET.SubElement(audio, "volume", type="VolumeInfo")
    for field in ["MasterVolume", "EffectVolume", "StreamVolume", "UiVolume", "AmbienceVolume"]:
        ET.SubElement(volume, field, type="float", value="0.6")
ET.ElementTree(base).write(root / "option.xml", encoding="utf-16", xml_declaration=True)
u = ct.windll.user32
ENUM = ct.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)


def label(h):
    buf = ct.create_unicode_buffer(256)
    u.SendMessageTimeoutW(h, 0x000D, len(buf), ct.byref(buf), 2, 400, None)
    return buf.value


def cls(h):
    buf = ct.create_unicode_buffer(128)
    u.GetClassNameW(h, buf, len(buf))
    return buf.value


def items(top):
    out = []

    @ENUM
    def take(h, _):
        if u.IsWindowVisible(h):
            out.append((h, cls(h), label(h)))
        return True

    u.EnumChildWindows(top, take, 0)
    return out


def find(pid):
    for _ in range(100):
        found = []

        @ENUM
        def accept(h, _):
            own = w.DWORD()
            u.GetWindowThreadProcessId(h, ct.byref(own))
            if own.value == pid and u.IsWindowVisible(h) and u.GetWindowTextLengthW(h) > 0:
                found.append(h)
            return True

        u.EnumWindows(accept, 0)
        if found:
            top = next((h for h in found if "画面、帧率与声音" in label(h)), 0)
            if top:
                return top
        time.sleep(0.07)
    raise RuntimeError("Owned settings window not visible")


def tab(top, x, wanted):
    widget = next(h for h, c, t in items(top) if "SysTabControl32" in c)
    u.PostMessageW(widget, 0x0201, 1, 11 * 65536 + x)
    u.PostMessageW(widget, 0x0202, 0, 11 * 65536 + x)
    for _ in range(30):
        if u.SendMessageW(widget, 0x130B, 0, 0) == wanted:
            time.sleep(0.2)
            return
        time.sleep(0.04)
    raise ValueError("Wrong tab")


def choices(top):
    return [h for h, c, t in items(top) if "COMBOBOX" in c and u.IsWindowEnabled(h)]


def click(top, name):
    b = next(h for h, c, t in items(top) if "BUTTON" in c and t == name)
    u.PostMessageW(b, 0xF5, 0, 0)


def center_y(handle):
    rect = w.RECT()
    if not u.GetWindowRect(handle, ct.byref(rect)):
        raise OSError("Owned control has no bounds")
    return (rect.top + rect.bottom) / 2


def background_box(top, controls):
    target = next(h for h, _, name in items(top) if name == "后台帧率上限")
    return min(controls, key=lambda h: abs(center_y(h) - center_y(target)))


def read_selection(h, number, write, wanted=1):
    if write and u.SendMessageW(h, 0x014E, wanted, 0) != wanted:
        raise AssertionError("set selection")
    index = u.SendMessageW(h, 0x0147, 0, 0)
    if index != wanted:
        raise AssertionError("selection did not persist")
    return {"tab": number, "index": index, "choice": label(h)}


def select(top, write):
    selected = []
    for number, (x, idx) in enumerate([(32, 0), (92, 1), (177, 2)]):
        tab(top, x, idx)
        controls = choices(top)
        if not controls:
            if number == 1 and mode == "source-shape":
                continue
            raise AssertionError("enabled selectors missing on tab " + str(number))
        background = background_box(top, controls) if number == 0 and args.background_20 else None
        for h in controls:
            wanted = 1
            if h == background:
                wanted = u.SendMessageW(h, 0x0158, -1, ct.c_wchar_p("20"))
                if wanted < 1:
                    raise AssertionError("Shipped 20 FPS background cap missing")
            selected.append(read_selection(h, number, write, wanted))
    return selected


def hash_file(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


option = root / "option.xml"
before = hash_file(option)
side = root / "launcher-player-video.xml"


def cycle(action):
    proc = subprocess.Popen([root / "KritikaLauncher.exe", "--settings"], cwd=root)
    try:
        top = find(proc.pid)
        keys = select(top, action == "save")
        click(top, "保存" if action == "save" else "取消")
        if proc.wait(timeout=12) != 0:
            raise AssertionError("launcher did not exit cleanly")
        return keys
    finally:
        if proc.poll() is None:
            try:
                top = find(proc.pid)
                u.PostMessageW(top, 0x0010, 0, 0)
                proc.wait(timeout=8)
            except (RuntimeError, subprocess.TimeoutExpired):
                proc.terminate()
                proc.wait(timeout=8)


saved = cycle("save")
h = hash_file(side)
fields = ET.fromstring(side.read_bytes()).attrib
if args.background_20 and fields.get("BackgroundMaxFrameRate") != "20":
    raise AssertionError("Wrong background fps on disk")
if len(fields) != len(saved) or any(not x for x in fields.values()):
    raise AssertionError("not every enabled field saved")
readback = cycle("cancel")
if saved != readback or hash_file(option) != before or hash_file(side) != h:
    raise AssertionError("cancel/restart difference")
a = {
    "scope": "Real isolated launcher; persisted selections do not prove the game applied them.",
    "tabs": 3,
    "enabled_choices": len(saved),
    "saved_field_values": fields,
    "reread_selection_equal": True,
    "original_option_unchanged": True,
    "sidecar_sha256": h,
}
(root / "settings-result.json").write_text(json.dumps(a, ensure_ascii=False, indent=2), encoding="utf8")
print(json.dumps(a, ensure_ascii=False))
