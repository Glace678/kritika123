"""【模块职责】把有来源的觉醒后必杀选项送进原小型 native 运镜与跳字预演。
【上游入口与下游输出】本机显式 Skill XML/摘要和私有作者故事板；输出真实镜头及跳字几何。
【线程模型与不变量】无服务连接、文件回写、网络技能调用或游戏资源上传。
【安全修改指南】仅证明已绑定的离线选项，不能把作者故事板和数字说成原版运行结果。
"""
from hashlib import sha256
from math import isfinite, tan
from os import fstat
import xml.etree.ElementTree as ET

from zenith_physics import integer, number, vector
from zenith_physics_camera import camera_take
from zenith_physics_hud import labels


MAX_SKILL_XML = 16 * 1024 ** 2


def value(node, name):
    field = node.find(name)
    return field.attrib.get("value", "") if field is not None else ""


def awakening(xml, expected, choice):
    if type(choice) is not dict or choice.keys() != {"skill", "profession", "action"}:
        raise ValueError("provide exact skill, profession and start action")
    if xml is None or not isinstance(expected, str) or len(expected) != 64:
        raise ValueError("awakening preview requires an explicit local skill XML and pinned digest")
    source = xml.resolve(strict=True)
    if not source.is_file() or source.suffix.lower() != ".xml":
        raise ValueError("expected bounded regular skill XML")
    with source.open("rb") as stream:
        size = fstat(stream.fileno()).st_size
        if not 0 < size <= MAX_SKILL_XML:
            raise ValueError("expected bounded regular skill XML")
        raw = stream.read(size + 1)
    if len(raw) != size or sha256(raw).hexdigest() != expected:
        raise ValueError("skill XML digest differs")
    if b"<!DOCTYPE" in raw.upper() or b"<!ENTITY" in raw.upper():
        raise ValueError("unsupported skill XML declaration")
    try:
        book = ET.fromstring(raw)
    except ET.ParseError as error:
        raise ValueError("invalid skill XML") from error
    return selection(book, expected, choice)


def selection(book, digest, chosen):
    rows = [row for row in book.findall("Skills/item") if value(row, "Id") == chosen["skill"]]
    if len(rows) != 1:
        raise ValueError("skill identity not unique")
    row = rows[0]
    needed = dict(OwnerClassType=chosen["profession"], SkillType="SPECIAL",
                  IsDeadlySkill="true", BeAwakenToLearn="true")
    if any(value(row, name) != expected or not expected for name, expected in needed.items()):
        raise ValueError("selected skill is not an awakening-gated active ultimate")
    start = value(row, "ActionListInfo/StartActionId")
    if not start or start != chosen["action"]:
        raise ValueError("skill/start action mismatch")
    return dict(**chosen, source_sha256=digest, classification="awakening-gated-SPECIAL-ultimate",
                activation="authored-local-preview-selection")


def dot(first, second):
    return sum(x * y for x, y in zip(first, second, strict=True))


def right(up, forward):
    x, y, z = up
    a, b, c = forward
    return y * c - z * b, z * a - x * c, x * b - y * a


def pixel(pose, world, width, height, field):
    view = [x - start for x, start in zip(world, pose["eye"], strict=True)]
    depth = dot(view, pose["forward"])
    if depth <= .01:
        raise ValueError("label anchor behind the real preview camera")
    scale = width * .5 / (depth * tan(field * .5))
    x = width * .5 + scale * dot(view, right(pose["up"], pose["forward"]))
    y = height * .5 - scale * dot(view, pose["up"])
    if not isfinite(x + y) or not (0 <= x <= width and 0 <= y <= height):
        raise ValueError("label anchor outside the owner viewport")
    return [x, y]


def shot_pair(api, descriptor, terrain):
    knots = descriptor["knots"]
    if not isinstance(knots, list) or len(knots) != 5:
        raise ValueError("storyboard needs exactly five author camera keys")
    choices = []
    for index in (0, 1):
        result = camera_take(api, dict(descriptor, knots=knots[index:index + 4]), terrain)
        choices.append(result)
    return choices


def entry(index, amount, anchor):
    value = integer(amount, 0, 2 ** 64 - 1)
    return dict(value=value, size=[17. * len(str(value)), 26.], anchor=anchor,
                serial=index + 1, lifetime=.6)


def same_point(api, hud, shots):
    viewport = [integer(size, 1, 32768) for size in hud["viewport"]]
    if len(viewport) != 2:
        raise ValueError("two-dimensional HD viewport required")
    horizontal = number(hud["fov_x"])
    if not .35 <= horizontal <= 2.5:
        raise ValueError("unsupported horizontal FOV")
    numbers = hud["numbers"]
    if not isinstance(numbers, list) or len(numbers) != 40:
        raise ValueError("the same-point preview must include all forty labels")
    segment = integer(hud["segment"], 0, 1)
    report = shots[segment]
    tick = integer(hud["camera_frame"], 0, len(report["frames"]) - 1)
    anchor = pixel(report["frames"][tick], vector(hud["world_position"], 3), *viewport, horizontal)
    label_spec = [entry(i, number, anchor) for i, number in enumerate(numbers)]
    output = labels(api, dict(labels=label_spec, viewport=viewport, steps=2, fps=report["fps"]))
    if any(len(frame["labels"]) != 40 for frame in output["frames"]) or len(output["frames"]) != 2:
        raise ValueError("native preview did not return every label")
    return dict(**output, viewport=viewport, field=horizontal, anchor=anchor,
                initial_labels=label_spec, camera_segment=segment, camera_frame=tick)


def preview(api, request, terrain, skill_xml, skill_sha):
    if type(request) is not dict or request.keys() != {"selection", "shot", "hud"}:
        raise ValueError("provide exactly selection, shot and HUD inputs")
    semantic = awakening(skill_xml, skill_sha, request["selection"])
    shots = shot_pair(api, request["shot"], terrain)
    hud = same_point(api, request["hud"], shots)
    return dict(scope="owned-offline-awakening-ultimate-preview", stock_game=False,
                original_action_runtime=False, authoritative_hit_values=False,
                semantic_source=semantic, native_segments=shots, native_hud=hud)
