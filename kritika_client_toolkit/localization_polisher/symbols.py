# 【模块职责】逐键对照已核对的原始简中、韩文词库，仅分类含字面方框的静态词条。
# 【上游入口与下游输出】localization-flash 可选读入两份原件，仅返回分组统计和摘要，不输出词条原文。
# 【线程模型与不变量】单线程核对原件哈希；简中完整键值必须相等，韩文同键符号须保持顺序和重复。
# 【安全修改指南（供人类与轻量 AI 阅读）】不猜变体或字体渲染，不把未知项算成通过；新修订须独立核查。

from hashlib import sha256
from io import BytesIO

from .catalog import SOURCE_SHA256
from .evidence import CONTROL
from .polish import entry


GEOMETRIC = frozenset("\u25a1\u25cb\u25a0\u25ce\u25c6\u25c1\u25bd\u25c7\u25b2")
MAX_BYTES = 40 * 1024 * 1024


def source_rows(path, digest, targets):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_BYTES:
        raise ValueError("Expected a regular original symbol dictionary")
    with path.open("rb") as source:
        raw = source.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES or sha256(raw).hexdigest() != digest:
        raise ValueError("Original symbol dictionary revision mismatch")
    values = {}
    for line in BytesIO(raw):
        if not line.startswith(b'tr "'):
            continue
        key, value = entry(line)
        if key in targets:
            if key in values:
                raise ValueError("Repeated original symbol key")
            values[key] = value
    return values


def geometry(value):
    return tuple(symbol for symbol in value if symbol in GEOMETRIC)


def reason(key, value, cn, ko):
    if key not in cn:
        return "missingOriginalChineseKey"
    if value != cn[key]:
        return "candidateChineseValueChanged"
    if key not in ko:
        return "missingOriginalKoreanKey"
    if geometry(value) != geometry(ko[key]):
        return "orderedSymbolsDiffer"
    return "sameKeySameSymbols"


def groups(candidates, cn, ko):
    classes = {
        "missingOriginalChineseKey": set(),
        "candidateChineseValueChanged": set(),
        "missingOriginalKoreanKey": set(),
        "orderedSymbolsDiffer": set(),
        "sameKeySameSymbols": set(),
    }
    for key, value in candidates.items():
        classes[reason(key, value, cn, ko)].add(key)
    return classes


def compare(candidates, cn_path, ko_path, summarize):
    cn = source_rows(cn_path, SOURCE_SHA256, candidates)
    ko_digest = CONTROL["FontConfig.txt"]
    ko = source_rows(ko_path, ko_digest, candidates)
    return {
        "scope": "staticOriginalLiteralBoxRowsNotRendered",
        "sources": {"originalChineseSha256": SOURCE_SHA256, "originalKoreanSha256": ko_digest},
        "groups": {name: summarize(keys) for name, keys in groups(candidates, cn, ko).items()},
    }
