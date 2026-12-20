"""【模块职责】将受信的离线装备预设 TSV 显示为普通装备 11 槽对照。
【上游入口与下游输出】工坊仅在启动时接收固定本机文本及 SHA；GET 只返回槽、定义和动作。
【线程模型与不变量】配置为不可变快照，浏览器不可更换文件或写入存档。
【安全修改指南】严格锁定 TSV 协议；绝不读取数据库、角色/账号或装备实例 UID。
"""
from hashlib import sha256
import json
from pathlib import Path
import re

from zenith_recipes import read_local, valid_sha

ROOT = Path(__file__).resolve().parent
PAGE = "/zenith/equipment-preview"
DATA = PAGE + "/data"
ASSETS = {
    PAGE: ("zenith_equipment_preview.html", "text/html; charset=utf-8"),
    "/zenith-equipment-preview.js": ("zenith_equipment_preview.js", "application/javascript; charset=utf-8"),
}
SLOTS = ("MAIN_WEAPON", "HEAD", "UPPER", "LOWER", "HAND", "FOOT", "NECK", "EAR", "FINGER", "BELT", "BELTACC")
WARNING = "Offline comparison only; EQUIP does not guarantee that apply will succeed."
TOKEN = re.compile(r"[A-Za-z][A-Za-z0-9_.-]{0,191}")
ACTIONS = {"KEEP", "CLEAR", "EQUIP", "MISSING"}


def arguments(parser):
    parser.add_argument("--equipment-preview", nargs=2, metavar=("TSV", "SHA256"))
    parser.add_argument("--equipment-preview-compare", nargs=2, metavar=("TSV", "SHA256"))


def valid_action(action, current, desired):
    if action == "KEEP":
        return current == desired
    if action == "CLEAR":
        return current != "-" and desired == "-"
    if action == "EQUIP":
        # The definition may match the current one even when the desired instance is different.
        return desired != "-"
    return action == "MISSING" and desired == "-"


def parse(raw):
    text = raw.decode("ascii").replace("\r\n", "\n")
    lines = text.rstrip("\n").split("\n")
    if len(lines) != 13 or lines[:2] != [WARNING, "SLOT\tCURRENT\tDESIRED\tACTION"]:
        raise ValueError("Expected EquipmentPresetPreview ordinary-slot TSV")
    rows = []
    for expected, line in zip(SLOTS, lines[2:], strict=True):
        fields = line.split("\t")
        if len(fields) != 4 or fields[0] != expected:
            raise ValueError("Equipment preview slots do not match the ordinary order")
        slot, current, desired, action = fields
        if not all(item == "-" or TOKEN.fullmatch(item) for item in (current, desired)):
            raise ValueError("Only equipment definition identifiers are accepted")
        if action not in ACTIONS or not valid_action(action, current, desired):
            raise ValueError("Invalid equipment preview action")
        rows.append(dict(slot=slot, current=current, desired=desired, action=action))
    return rows


def load(selection):
    path, expected = selection
    raw = read_local(Path(path), 16 * 1024)
    if not valid_sha(expected) or sha256(raw).hexdigest() != expected:
        raise ValueError("Equipment preview SHA-256 mismatch")
    return parse(raw)


def configure(args):
    primary = args.equipment_preview
    compare = args.equipment_preview_compare
    if primary is None:
        if compare is not None:
            raise ValueError("Second equipment preview requires the first TSV")
        return None
    views = [load(primary)]
    if compare is not None:
        views.append(load(compare))
    return json.dumps(views, separators=(",", ":")).encode("ascii")


def get(handler):
    path = handler.path
    if path == DATA:
        content = handler.server.zenith_equipment_preview
        if content is None:
            handler.send_error(404)
        else:
            handler.reply(content, "application/json; charset=utf-8")
        return True
    if path not in ASSETS:
        return False
    name, kind = ASSETS[path]
    handler.reply((ROOT / name).read_bytes(), kind)
    return True
