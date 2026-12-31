# 【模块职责】只保存人工核验的简体中文增量，不复制整行原文或词库。
# 【上游入口与下游输出】polish 接收 UTF-8 行字节；编辑范围是未反转义的 Unicode 码点，右界不含。
# 【线程模型与不变量】每个键只改一次；校验包括原始行的 CRLF，源文件不同则拒绝套用。
# 【安全修改指南（供人类与轻量 AI 阅读）】调整位置必须核对行哈希、标记顺序和kred/金币等单位，不改未知关卡数值。

import re
import unicodedata
from collections.abc import Mapping
from typing import NamedTuple

from .placeholders import extract_placeholder_signature
from .text_encoding import check_text_cleanliness
SHA256_HEX = re.compile(r"^[0-9a-f]{64}$")
VALID_KINDS = frozenset({"translation", "escape", "bullet"})
_HANGUL = re.compile(r"[\u1100-\u11ff\u3130-\u318f\ua960-\ua97f\uac00-\ud7ff\uffa0-\uffdc]")
_VALID_PLACEHOLDER = re.compile(r"%[A-Za-z][A-Za-z0-9_]*%")
_BROKEN_PLACEHOLDER = re.compile(r"%[A-Za-z_]|%%")
_VALID_TAG = re.compile(r"<[^<>]+>")
_BAD_ESCAPE = re.compile(r"\\(?![ntr\\\"'])|\\\\n")


class Edit(NamedTuple):
    line_sha256: str
    start: int
    stop: int
    replacement: str
    kind: str
    font_item_labels: bool = False


SOURCE_SHA256 = "9f1dc8c1c6980110180caaf0334969329fd8964a6ca3dd43f439c024f8516a07"
EDITS = {
    "Guide.Quest_Guide.Quest_Guide_026.BeginDesc": Edit(
        "59b9f48637791d05894b23ab88e79923cd858fb9ee8532a0ce298f1bce8fafe9",
        227, 228, "", "translation",
    ),
    "Guide.Quest_Guide.Quest_Guide_CN_032.BeginDesc": Edit(
        "72f5a06fe9f6cdfbdd5452905ba5ec990de6b509e8138b8df1380c14af3fb116",
        667, 670, "\\n", "escape",
    ),
    "Item.Consume_Essence.Essence_HE_MY_BF_03.Desc": Edit(
        "f0c151ed0f3c90772f28606d14e55038902618527ddad9baf312cd88927b1fc2",
        58, 60, "·术", "translation", True,
    ),
    "Item.Consume_Essence.Essence_HE_MY_BF_03_Bind.Desc": Edit(
        "ae5fb3e41a66a3dd1709d1e8ec2a93098edeee06f870fd2beec87f145bcc7894",
        58, 60, "·术", "translation", True,
    ),
    "Quest.Quest.Overcome_001_DARKSTALKER.BeginDesc": Edit(
        "b9e202db8ca01d27568569c07ec77ecbb9d290754cc17065f1b34de23d01958d",
        31, 50, "。", "translation",
    ),
    "Quest.Quest.Overcome_003_GALAXYLORD.BeginDesc": Edit(
        "230d7ba2ce3b33437fde356a00b253d15494f8e34838592ad58608563fb2e316",
        54, 57, "\\n", "escape",
    ),
    "Quest.Quest.Overcome_004_GALAXYLORD_Ca.BeginDesc": Edit(
        "24d361dbd7bfbbf23929a2d65cc54aafd3dd30c8018ab29665afc459cbb7f0a1",
        52, 55, "\\n", "escape",
    ),
    "Quest.Quest.RgEx_St04_002.SubTitle": Edit(
        "3922efb16a10cfc51f7420c68bd7178283b196d5ee1c647f29731eea79036059",
        12, 13, "层", "translation",
    ),
    "UiAs.CashShop.CashShop_TodayItemList.CancellationInfomation": Edit(
        "785d245b8b1aebe32d15bd841288e2d50bbe3d074a27ca6b5178851831ba5340",
        32, 69, "（购买后 7 天内可撤销本次购买。）", "translation",
    ),
    "UiAs.CashShop.CashShop_TodayItemList.NotCancellationInfomation": Edit(
        "df42689e70ca3bff201bdc89f33891f8bb0f14d0eb867417ba76292ff7e01ba2",
        32, 62, "（购买后不可撤销本次购买。）", "translation",
    ),
    "UiAs.CashShop_KredMileagePanel.NoItem": Edit(
        "a75c77f96c740e537259c3cbb86b4c5c7c8090b96e38eafa860990f54105f654",
        0, 14, "暂无可兑换的道具。", "translation",
    ),
    "UiAs.CashShop_KredMileagePanel.YesItem": Edit(
        "c667ab42e4c9bd79d3ed01136af1b85e174b7947babe1180295f733400a73516",
        0, 30, "确定使用积分兑换 %itemName% 吗？", "translation",
    ),
    "UiAs.EventIcon.GmEvent_DROP": Edit(
        "67724984b568664e51bbf051175ee5e345b8498ea18e94180ae059406848586d",
        32, 35, "：", "translation",
    ),
    "UiAs.FriendManagement.FriendPointTooltip.Content0": Edit(
        "855c19e73247415efdf6899ce321d1000812c1be5e71fc56fce5347ca8f394c6",
        0, 1, "·", "bullet",
    ),
    "UiAs.FriendManagement.FriendPointTooltip.Content1": Edit(
        "46e1fb78555209a5a52af72f19650973c235958ab09d8848f9c8627bd63b94a7",
        0, 1, "·", "bullet",
    ),
    "UiAs.FriendManagement.FriendPointTooltip.Content2": Edit(
        "3f3984d6d831cce37c0e7bb21534b71bcdb2fc0becf104a5e4137c85319509a0",
        0, 1, "·", "bullet",
    ),
    "UiAs.Market_Register.setKredCurrencyType.Gold": Edit(
        "47f43c7835a43968018387ed325a7076d34a736d0260b7789418bf04d88badf1",
        0, 24, "手续费 %rate%%（最低 %min% 金币）", "translation",
    ),
    "UiAs.Market_Register.setKredCurrencyType.Kred": Edit(
        "eb471b464667001ab38d3f6b7f7610796a4059ea2586edcfd35f5298aa825032",
        0, 25, "手续费 %rate%%（最低 %min% kred）", "translation",
    ),
}


def is_sha256_hex(value):
    return isinstance(value, str) and bool(SHA256_HEX.fullmatch(value))


def validate_clean_text(text, *, allow_empty=False, allow_quotes=True):
    if not isinstance(text, str):
        raise ValueError("Translation text must be a string")
    if not allow_empty and not text.strip():
        raise ValueError("Translation text must not be empty or blank")
    if _HANGUL.search(text):
        raise ValueError("Residual Hangul in translation text")
    if not allow_quotes and '"' in text:
        raise ValueError("Unescaped quote in translation text")
    for ch in text:
        if unicodedata.category(ch)[0] == "C" or ch in ("\ufffd", "\u25a1"):
            raise ValueError(f"Encoding pollution character U+{ord(ch):04X}")


def _validate_placeholders(text):
    without_vars = _VALID_PLACEHOLDER.sub("", text)
    if _BROKEN_PLACEHOLDER.search(without_vars):
        raise ValueError("Malformed percent placeholder fragment")
    without_tags = _VALID_TAG.sub("", text)
    if "<" in without_tags or ">" in without_tags:
        raise ValueError("Unclosed tag placeholder fragment")
    if _BAD_ESCAPE.search(text):
        raise ValueError("Invalid escape sequence in replacement")
    depth = 0
    for ch in text:
        depth += (ch == "{") - (ch == "}")
        if depth < 0:
            raise ValueError("Unbalanced brace placeholder")
    if depth != 0:
        raise ValueError("Unbalanced brace placeholder")


def _field_issues(key, edit):
    if not isinstance(key, str) or not key.strip():
        yield "blank_key", "Invalid edit key"
    if not isinstance(edit, Edit):
        yield "invalid_edit_type", f"Invalid Edit entry for {key}"
        return
    if not is_sha256_hex(edit.line_sha256):
        yield "invalid_line_sha256", f"Invalid line_sha256 for {key}"
    if type(edit.start) is not int or type(edit.stop) is not int or not 0 <= edit.start < edit.stop:
        yield "invalid_span", f"Invalid edit slice bounds for {key}"
    if not isinstance(edit.kind, str) or edit.kind not in VALID_KINDS:
        yield "invalid_edit_kind", f"Unknown edit kind for {key}: {edit.kind}"
    if not isinstance(edit.replacement, str):
        yield "non_string_replacement", "Translation text must be a string"


def inspect_edit(key, edit):
    """Return the same diagnostic codes and placeholder signature to both publishing and reports."""
    issues = list(_field_issues(key, edit))
    text = edit.replacement if isinstance(edit, Edit) and isinstance(edit.replacement, str) else ""
    signature = extract_placeholder_signature(text)
    try:
        if isinstance(key, str):
            check_text_cleanliness(key)
        check_text_cleanliness(text)
        validate_clean_text(text, allow_empty=True)
        _validate_placeholders(text)
    except ValueError as problem:
        issues.append(("invalid_edit_text", str(problem)))
    issues.extend(("invalid_placeholder", issue) for issue in signature.errors)
    return issues, signature


def audit_catalog_edit(key: str, edit) -> dict:
    findings, sig = inspect_edit(key, edit)
    issues = [description for _, description in findings]
    return {
        "key": key,
        "kind": getattr(edit, "kind", ""),
        "status": "CRITICAL" if issues else "OK",
        "issues": issues,
        "signature": sig.to_dict(),
    }


def validate_edits(edits: Mapping[str, Edit] = EDITS, source_sha256=None) -> Mapping[str, Edit]:
    """校验全部词条后返回原键到 Edit 的映射；数量用 len，逐条报告用 audit_catalog_edit。"""
    source_digest = SOURCE_SHA256 if source_sha256 is None else source_sha256
    if not is_sha256_hex(source_digest):
        raise ValueError("Invalid SOURCE_SHA256 digest")
    if not isinstance(edits, Mapping):
        raise ValueError("Edits table must be a mapping")
    for key, edit in edits.items():
        issues, _ = inspect_edit(key, edit)
        if issues:
            raise ValueError(issues[0][1])
    return edits
