# 【模块职责】逐行核对游戏语言映射，保留源文件原始字节、标记及变量。
# 【上游入口与下游输出】中文字体配置只读流入，输出到调用者提供的私有新文件，回执仅含统计和校验码。
# 【线程模型与不变量】单进程扫描，整个词库键唯一；未知三问号只标记，不猜测真实输出。
# 【安全修改指南（供人类与轻量 AI 阅读）】先以新旧词库和 Java 读取器复测。源哈希、行哈希和变量序列缺一不可。

from collections import Counter
from hashlib import sha256
import re

from .catalog import EDITS, SOURCE_SHA256
from .placeholders import assert_placeholder_parity

HANGUL = re.compile(r"[\u1100-\u11ff\u3130-\u318f\ua960-\ua97f\uac00-\ud7ff\uffa0-\uffdc]")
PROTECTED = re.compile(r"%[a-zA-Z][a-zA-Z0-9_]*%|%|<[^>]+>|\{|\}|\\[ntr\\\"']|\"")
# In reviewed FontConfig item descriptions these braces display localised item labels, not format arguments.
# Keep the general placeholder grammar strict; percent codes, digits and nested braces are never label text.
FONT_ITEM_LABEL = re.compile(r"\{(?:\[[\u3400-\u9fff]+\])*[\u3400-\u9fff\uac00-\ud7a3]+[.\u00b7\u3400-\u9fff\uac00-\ud7a3]*\}")
MARKERS = {
    "hangul": HANGUL,
    "questionRun": re.compile(r"\?{3}"),
    "literalBoxes": re.compile(r"[\u25a1\ufffd]"),
    "unresolvedUi": re.compile(r"\bUI_STRING_KEY_[A-Za-z0-9_]+"),
    "doubleEscape": re.compile(r"\\\\n"),
}
HEADER = (b'\xef\xbb\xbf[FontConfig "zh-Hans"]\r\n', b'fontlib "fonts_ch.swf"\r\n', b'map "$NormalFont" = ')


def entry(raw):
    if not raw.startswith(b'tr "') or not raw.endswith(b'"\r\n'):
        raise ValueError("Invalid translation line")
    key, separator, payload = raw[4:-3].partition(b'" = "')
    if not separator or not key or b'"' in key:
        raise ValueError("Invalid translation key")
    text = payload.decode("utf-8")
    if "\r" in text or "\n" in text:
        raise ValueError("Unexpected line break")
    return key.decode("utf-8"), text


def signature(text):
    return PROTECTED.findall(text)


def replace(raw, text, edit):
    if sha256(raw).hexdigest() != edit.line_sha256:
        raise ValueError("Row changed since review")
    if not 0 <= edit.start < edit.stop <= len(text):
        raise ValueError("Edit outside reviewed text")
    result = text[:edit.start] + edit.replacement + text[edit.stop:]
    control = text
    if edit.kind == "escape":
        if text.count(r"\\n") != 1:
            raise ValueError("Expected exactly one redundant escape")
        control = text.replace(r"\\n", r"\n")
    source_format, target_format = control, result
    if edit.font_item_labels:
        source_format = FONT_ITEM_LABEL.sub(r"{\g<0>}", control)
        target_format = FONT_ITEM_LABEL.sub(r"{\g<0>}", result)
    assert_placeholder_parity(source_format, target_format, allow_positional_reorder=False)
    if signature(control) != signature(result):
        raise ValueError("Markup or parameter mismatch")
    if HANGUL.search(result) or "\r" in result or "\n" in result or text == result:
        raise ValueError("Invalid correction")
    return result


class Inventory:
    def __init__(self):
        self.counts = Counter({mark: 0 for mark in MARKERS})
        self.units = set()

    def observe(self, text, mirror=None):
        self.units.update(text)
        if mirror is not None:
            mirror.units.update(text)
        for mark, pattern in MARKERS.items():
            if pattern.search(text):
                self.counts[mark] += 1
                if mirror is not None:
                    mirror.counts[mark] += 1


class Polish:
    def __init__(self, control=None):
        self.control = dict(control or {})
        self.before = Inventory()
        self.after = Inventory()
        self.first = sha256()
        self.last = sha256()
        self.seen = set()
        self.matches = Counter()
        self.changed = {}

    def translate(self, raw):
        key, text = entry(raw)
        if key in self.seen:
            raise ValueError("Duplicate translation key")
        self.seen.add(key)
        if key not in self.control and key not in EDITS:
            self.before.observe(text, self.after)
            return raw

        self.before.observe(text)
        if key in self.control:
            if text != "???":
                raise ValueError("Changed question-run meaning")
            text = self.control[key]
            self.matches["explicitUnknown"] += 1
        else:
            edit = EDITS[key]
            text = replace(raw, text, edit)
            self.matches[edit.kind] += 1
        self.changed[key] = sha256(text.replace(r"\n", "\n").encode()).hexdigest()
        self.after.observe(text)
        return b'tr "' + key.encode() + b'" = "' + text.encode() + b'"\r\n'

    def append(self, direct, output):
        for key, text in sorted(direct.items()):
            if key in self.seen:
                raise ValueError("Would shadow existing translation")
            line = ('tr "' + key + '" = "' + text + '"\r\n').encode("utf-8")
            if entry(line) != (key, text):
                raise ValueError("Alias round trip")
            output.write(line)
            self.last.update(line)
            self.after.observe(text)

    def scan(self, original, output, direct=None):
        trailer = False
        for number, raw in enumerate(original):
            self.first.update(raw)
            if trailer or len(raw) > 16384:
                raise ValueError("Unexpected language file layout")
            if number < len(HEADER):
                if not raw.startswith(HEADER[number]):
                    raise ValueError("Unexpected language header")
            elif raw == b"\r\n":
                self.append(direct or {}, output)
                trailer = True
            else:
                raw = self.translate(raw)
            self.last.update(raw)
            output.write(raw)
        if not trailer or self.first.hexdigest() != SOURCE_SHA256:
            raise ValueError("Unsupported language revision")
        if self.changed.keys() != EDITS.keys() | self.control.keys() or len(self.seen) != 292721:
            raise ValueError("Unaccounted translation")
        return {
            "entries": len(self.seen) + len(direct or {}), "originalEntries": len(self.seen),
            "reviewedEdits": self.matches,
            "before": self.before.counts, "after": self.after.counts,
            "original": self.first.hexdigest(), "overlay": self.last.hexdigest(),
            "javaValues": self.changed, "formalAcceptance": False,
        }
