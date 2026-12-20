"""【模块职责】将受信的离线装备预设 TSV 显示为普通装备 11 槽对照。
【上游入口与下游输出】工坊仅在启动时接收固定本机文本及 SHA；GET 只返回槽、定义和动作。
【线程模型与不变量】配置为不可变快照，浏览器不可更换文件或写入存档。
【安全修改指南】严格锁定 TSV 协议；绝不读取数据库、角色/账号或装备实例 UID。
"""
from decimal import Decimal, localcontext
from hashlib import sha256
import json
from pathlib import Path
import re

from zenith_recipes import read_local, valid_sha

ROOT = Path(__file__).resolve().parent
PAGE = "/zenith/equipment-preview"
DATA = PAGE + "/data"
PANEL = PAGE + "/panel-data"
ASSETS = {
    PAGE: ("zenith_equipment_preview.html", "text/html; charset=utf-8"),
    "/zenith-equipment-preview.js": ("zenith_equipment_preview.js", "application/javascript; charset=utf-8"),
}
SLOTS = ("MAIN_WEAPON", "HEAD", "UPPER", "LOWER", "HAND", "FOOT", "NECK", "EAR", "FINGER", "BELT", "BELTACC")
WARNING = "Offline comparison only; EQUIP does not guarantee that apply will succeed."
TOKEN = re.compile(r"[A-Za-z][A-Za-z0-9_.-]{0,191}")
ACTIONS = {"KEEP", "CLEAR", "EQUIP", "MISSING"}
PANEL_STATUS = re.compile(r"[A-Za-z0-9_]{1,80}")
PANEL_ROW_LIMIT = 128
NUMBER = re.compile(r"[+-]?[0-9]+(?:\.[0-9]+)?(?:[Ee][+-]?[0-9]{1,3})?")


def arguments(parser):
    parser.add_argument("--equipment-preview", nargs=2, metavar=("TSV", "SHA256"))
    parser.add_argument("--equipment-preview-compare", nargs=2, metavar=("TSV", "SHA256"))
    parser.add_argument("--equipment-preview-panel", nargs=2, metavar=("TSV", "SHA256"))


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


def read_pinned(selection):
    path, expected = selection
    raw = read_local(Path(path), 16 * 1024)
    if not valid_sha(expected) or sha256(raw).hexdigest() != expected:
        raise ValueError("Equipment preview SHA-256 mismatch")
    return raw


def panel_value(text):
    if text == "-":
        return None
    if len(text) > 64 or not NUMBER.fullmatch(text):
        raise ValueError("Expected finite decimal panel values")
    value = Decimal(text)
    if abs(value.adjusted()) > 400:
        raise ValueError("Panel value exceeds local decimal bounds")
    return value


def difference(before_text, after_text):
    before, after = panel_value(before_text), panel_value(after_text)
    if before is None and after is None:
        raise ValueError("Both panel values are missing")
    if before is None or after is None:
        return None
    # Bound both exponents before subtracting; this precision keeps the source decimal intervals exact.
    with localcontext() as context:
        context.prec = 1024
        delta = after - before
    return format(delta, "+f") if delta else "0"


def parse_panel(raw):
    text = raw.decode("ascii").replace("\r\n", "\n").removesuffix("\n")
    header, *rows = text.split("\n")
    if header != "STATUS\tBEFORE\tAFTER" or len(rows) > PANEL_ROW_LIMIT:
        raise ValueError("Expected redacted compare-panel TSV")
    result, seen = [], set()
    for line in rows:
        fields = line.split("\t")
        if len(fields) != 3 or not PANEL_STATUS.fullmatch(fields[0]) or fields[0] in seen:
            raise ValueError("Unexpected or repeated compare-panel field")
        name, before, after = fields
        seen.add(name)
        result.append(dict(status=name, before=before, after=after, delta=difference(before, after)))
    return result


def wire(value):
    return json.dumps(value, separators=(",", ":")).encode("ascii")


def configure(args):
    primary, compare, panel = args.equipment_preview, args.equipment_preview_compare, args.equipment_preview_panel
    if primary is None and compare is not None:
        raise ValueError("Second equipment preview requires the first TSV")
    result = {}
    if primary is not None:
        views = [parse(read_pinned(primary))]
        if compare is not None:
            views.append(parse(read_pinned(compare)))
        result[DATA] = wire(views)
    if panel is not None:
        result[PANEL] = wire(parse_panel(read_pinned(panel)))
    return result


def get(handler):
    path = handler.path
    if path in (DATA, PANEL):
        selection = handler.server.zenith_equipment_preview
        content = selection.get(path) if selection else None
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
