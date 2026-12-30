# 【模块职责】严格解析练习室手柄反馈配置并组合宿主已确认的反馈事件。
# 【上游入口与下游输出】显式只读路径和已确认事件输入；输出瞄准倍率与时限振动值，不接硬件。
# 【线程模型与不变量】配置不可变；以调用方单调毫秒为准，无后台线程或外部副作用。
# 【安全修改指南（供人类与轻量 AI 阅读）】保留原字段拼写，不能从操作输入推断命中或技能。

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal
from os import fstat
from pathlib import Path
import re
from types import MappingProxyType
from typing import NamedTuple
import unicodedata
from xml.etree import ElementTree

MAX_CONFIG_BYTES = 65_536
MAX_SKILLS = 512
MAX_SKILL_LENGTH = 128
MAX_DURATION_MS = 10_000
MAX_AIM_SCALE = 16
MAX_EVENTS = 1024
MAX_TIME = 2**63 - 1
MAX_MOTOR = 65_535
INTEGER = re.compile(r"[0-9]{1,5}")
NUMBER = re.compile(r"[0-9]{1,5}(?:\.[0-9]{1,9})?")
PAD_TYPE = "Apple::Sdb::GamepadInfo"
VIBRATION_TYPE = PAD_TYPE + "::Vibration"


class Vibration(NamedTuple):
    left_u16: int
    right_u16: int
    duration_ms: int


@dataclass(frozen=True)
class Feedback:
    aim_scale: float
    receive: Vibration
    hit: Vibration
    skills: Mapping[str, Vibration]


@dataclass(frozen=True)
class ConfirmedFeedback:
    kind: str
    at_ms: int
    skill: str | None = None


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def whitespace(value):
    return not value or value.isspace()


def check_container(element, attributes):
    require(element.attrib == attributes, "Unexpected attributes at " + element.tag)
    require(whitespace(element.text), "Unexpected text at " + element.tag)


def children(element, required):
    result = {}
    for child in element:
        require(child.tag in required and child.tag not in result, "Unknown or duplicate field")
        require(whitespace(child.tail), "Unexpected XML tail")
        result[child.tag] = child
    require(result.keys() == required, "Missing XML field")
    return result


def scalar(element, tag_type):
    valid = element.attrib.keys() == {"type", "value"} and element.get("type") == tag_type
    require(valid and not len(element) and whitespace(element.text), "Invalid scalar " + element.tag)
    return element.attrib["value"]


def motor(element):
    value = scalar(element, "uint16")
    require(INTEGER.fullmatch(value), "Invalid motor integer")
    speed = int(value)
    require(speed <= MAX_MOTOR, "Motor speed outside uint16")
    return speed


def decimal_value(element):
    value = scalar(element, "float")
    require(NUMBER.fullmatch(value), "Invalid decimal")
    return Decimal(value)


def read_vibration(element, attributes):
    check_container(element, attributes)
    fields = children(element, {"LeftMoterSpeed", "RightMotorSpeed", "Duration"})
    # Local interpretation: Duration's decimal unit is seconds. No device timing claim.
    duration = decimal_value(fields["Duration"]) * 1000
    require(0 <= duration <= MAX_DURATION_MS and duration == int(duration), "Invalid duration")
    return Vibration(motor(fields["LeftMoterSpeed"]), motor(fields["RightMotorSpeed"]), int(duration))


def check_skill(name):
    require(type(name) is str and 0 < len(name) <= MAX_SKILL_LENGTH, "Invalid skill key")
    require(name == unicodedata.normalize("NFC", name), "Invalid skill normalization")
    require(not any(char.isspace() or unicodedata.category(char).startswith("C") for char in name),
            "Unexpected character in skill key")


def skill_table(element):
    check_container(element, {"type": "associative_array"})
    require(len(element) <= MAX_SKILLS, "Too many skill entries")
    skills = {}
    identities = set()
    for item in element:
        require(item.tag == "item" and whitespace(item.tail), "Unexpected skill item")
        check_container(item, {"type": "pair"})
        fields = children(item, {"key", "value"})
        name = scalar(fields["key"], "wstring")
        check_skill(name)
        identity = name.casefold()
        require(identity not in identities, "Duplicate skill key")
        identities.add(identity)
        skills[name] = read_vibration(fields["value"], {"type": VIBRATION_TYPE})
    return MappingProxyType(skills)


def parse_feedback(data):
    require(0 < len(data) <= MAX_CONFIG_BYTES, "Invalid configuration size")
    text = data.decode("utf-8-sig")
    require("<!" not in text, "XML declarations, entities and comments are not allowed")
    try:
        root = ElementTree.fromstring(text)
    except ElementTree.ParseError as exc:
        raise ValueError("Malformed feedback XML") from exc
    require(root.tag == "allm", "Unexpected XML root")
    check_container(root, {"version": "(0,0)"})
    info = children(root, {"GamepadInfo"})["GamepadInfo"]
    check_container(info, {"type": PAD_TYPE})
    fields = children(info, {"GotHit", "HitTarget", "SkillVibrations", "AutoTargetAngleExtendRate"})
    aim = decimal_value(fields["AutoTargetAngleExtendRate"])
    require(0 <= aim <= MAX_AIM_SCALE, "Aim scale outside local range")
    return Feedback(
        float(aim),
        read_vibration(fields["GotHit"], {"type": VIBRATION_TYPE}),
        read_vibration(fields["HitTarget"], {}),
        skill_table(fields["SkillVibrations"]),
    )


def load_feedback(path: Path) -> Feedback:
    """Read a bounded UTF-8 resource without rewriting it or selecting a fallback."""
    require(not path.is_symlink() and path.is_file(), "Expected a regular configuration file")
    with path.open("rb") as source:
        size = fstat(source.fileno()).st_size
        require(0 < size <= MAX_CONFIG_BYTES, "Invalid configuration size")
        data = source.read(size + 1)
    require(len(data) == size, "Invalid configuration size")
    return parse_feedback(data)


def event_vibration(config, event, now_ms):
    require(type(event) is ConfirmedFeedback, "Expected an explicit confirmed feedback event")
    require(type(event.at_ms) is int and 0 <= event.at_ms <= now_ms, "Invalid confirmed event timestamp")
    if event.kind == "skill":
        check_skill(event.skill)
        return config.skills.get(event.skill)
    require(event.skill is None, "Skill name requires a confirmed skill event")
    if event.kind == "receive":
        return config.receive
    if event.kind == "hit":
        return config.hit
    raise ValueError("Unsupported confirmed feedback kind")


def compose_feedback(config: Feedback, events: Iterable[ConfirmedFeedback], now_ms: int) -> Vibration:
    """Combine active events by channel maxima; duration is until the next expiry."""
    require(type(now_ms) is int and 0 <= now_ms <= MAX_TIME, "Invalid current timestamp")
    left = 0
    right = 0
    duration = MAX_DURATION_MS
    for count, event in enumerate(events, start=1):
        require(count <= MAX_EVENTS, "Too many confirmed events")
        vibration = event_vibration(config, event, now_ms)
        if vibration is None:
            continue
        remaining = vibration.duration_ms - (now_ms - event.at_ms)
        if remaining <= 0 or not (vibration.left_u16 or vibration.right_u16):
            continue
        left = max(left, vibration.left_u16)
        right = max(right, vibration.right_u16)
        duration = min(duration, remaining)
    if not (left or right):
        duration = 0
    return Vibration(left, right, duration)
