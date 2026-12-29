"""【模块职责】确定性编译32职业自有视觉表现点，不改原战斗状态或指令。
【上下游】只读动作XML与已审核VFX样例，输出独立可回滚视觉包及逐动作附件证据。
【不变量】保留原事件顺序、过滤保护动作、最多4个无歧义标记；绝不把视觉表现当作已确认命中。
【修改指南】真实原文32表旧新标记与输出逐文件比对，只写独立测试目录。"""

import argparse
import copy
import json
import math
from pathlib import Path
import re
from xml.etree import ElementTree as ET

from p9_bundle import stage, js, digest
from p9_water_fx import encoded

RULES = json.loads(
    (Path(__file__).resolve().parents[1] / "config/p9-combat-impact-matrix.json").read_text("utf8")
)


def field(node, name, default=""):
    leaf = node.find(name)
    return leaf.get("value", default) if leaf is not None else default


def classify(action):
    name = field(action, "Id")
    states = [field(el, "Id") for el in action.findall("States/item")]
    labels = []
    if re.search(r"normal|attack|_atk|combo", name, re.I):
        labels.append("combo")
    if re.search(r"dash|rush|evade|sprint", name, re.I):
        labels.append("dash")
    if re.search(r"catch|grab|holdposition|throwactor", name + " " + " ".join(states), re.I):
        labels.append("grab")
    if re.search(r"crash|breakarmor|shatter", name, re.I):
        labels.append("break")
    if re.search(r"^EX[A-Z]|_EX(?:_|$)|awak|ultimate|superfinish", name):
        labels.append("ex")
    if re.search(r"finish|heavy|smash|last|final|_end$|blast", name, re.I):
        labels.append("heavy")
    return next((n for n in ("ex", "break", "heavy") if n in labels), "light"), labels


def state_marker(action, state, tier, span):
    tag = field(state, "Id")
    if not tag.startswith("CreateProjectile") and tag != "ProjectilesActionChange":
        return None
    if re.search("ByBuff|HasBuff|SkillLearn|StatusCondition|TrueFalse|SwitchBy", tag):
        return None
    params = {field(entry, "key"): field(entry, "value") for entry in state.findall("Params/item")}
    source = params.get("ProjectileId", "")
    if not source and tag == "CreateProjectileByImprinting":
        # Inline marker, no change to conditional selection between original variants.
        source = (
            params.get("ProjectileId_Imprinting", "")
            if params.get("ProjectileId_NoImprinting")
            else ""
        )
    start = float(field(state, "StartTime", "-1"))
    if not source or not 0 <= start <= span - 0.04:
        return None
    if re.search("boss|warning|redcircle|danger|telegraph", source, re.I):
        return None
    level = tier
    if level == "light" and re.search(
        "smash|crush|impact|final|punch|kick|blast|pierc|explosion|charge|slam|crash|heavy|burst|thunder|bomb|"
        "meteor|uppercut|hammer|shatter|super|finish|big|explode|counter|dragon|overrev|power|rampage|full",
        field(action, "Id") + " " + source,
        re.I,
    ):
        level = "heavy"
    return round(start, 3), tag, source, level


def markers(action, tier, labels):
    """Timed visual cues, not assertions that a server hit was registered."""
    if "grab" in labels or re.search(
        "victory|idle|stand|stageclear|intro|dying|death|appear|warp|movie|tutorial|loading|greeting|dead",
        field(action, "Id"),
        re.I,
    ):
        return [], "protected"
    fx = action.find("Effects")
    if fx is None or fx.get("type") != "array" or action.find(".//AoeVisualInfo") is not None:
        return [], "no safe slot"
    if field(action, "ActionType").casefold() != "all":
        return [], "passive"
    span = float(field(action, "PlayTime", "-1"))
    if not math.isfinite(span) or not 0 < span <= 60:
        return [], "sentinel or tail"
    candidate = []
    for state in action.findall("States/item"):
        cue = state_marker(action, state, tier, span)
        if cue is not None:
            candidate.append(cue)
    markers = []
    for t, tag, source, layer in sorted(candidate):
        if markers and round(t - markers[-1]["at"], 3) < 0.10:
            continue
        markers.append(dict(at=t, state=tag, projectile=source, layer=layer))
        if len(markers) >= 4:
            break
    return markers, "eligible" if markers else "no unambiguous cast"


def eligible(a, labels):
    marks, reason = markers(a, classify(a)[0], labels)
    return (marks[0]["at"] if marks else None), reason


class Effects:
    def __init__(self, root):
        self.fx = ET.parse(next(root.rglob("Player_Hit_03.effectInfo"))).getroot()
        self.light = ET.parse(
            next(root.rglob("Legendary_WaterRipple_FootPrint_01a.effectInfo"))
        ).getroot()
        self.shake = ET.parse(next(root.rglob("F_Lolita_02_Dark_Chapter02_P.camerashakeinfo"))).getroot()
        self.spark = ET.parse(next(root.rglob("Legendary*Light*.particleinfo2"))).getroot()
        self.out = {}
        self.cache = {}

    def add(self, path, obj):
        self.out["AppleMain" + path] = (None, encoded(obj))
        return path

    def create(self, tier, time):
        # Emitter timing follows a documented projectile creation event.
        # This is not a hit confirmation; host callbacks below handle confirmed contact.
        key = (tier, round(time * 1000))
        if key in self.cache:
            return self.cache[key]
        p = RULES["layers"][tier]
        base = copy.deepcopy(self.fx)
        body = base.find("EffectData")
        body.find("ScreenEvents")[:] = []
        camera = body.find("CameraEvents")
        template = copy.deepcopy(camera[0])
        camera[:] = []
        for i in range(4):
            amp = p["amplitude"] * math.exp(-RULES["decay"] * i / 4)
            shake = copy.deepcopy(self.shake)
            shake.find(".//Amplitude").set("value", f"({amp:.6f}, {amp * RULES['lateralRatio']:.6f})")
            shake.find(".//Frequency").set("value", "14.0")
            shake.find(".//Distance").set("value", "12.0")
            filename = self.add(f"/Effect/CameraShake/p9_{tier}_{i}.camerashakeinfo", shake)
            seg = copy.deepcopy(template)
            seg.find("StartTime").set("value", f"{time + p['shakeMs'] * i / 4000:.6f}")
            seg.find("EndTime").set("value", f"{time + p['shakeMs'] * (i + 1) / 4000:.6f}")
            seg.find("Filename").set("value", filename)
            camera.append(seg)
        glow = copy.deepcopy(self.light.find(".//DynamicLightEvents/item"))
        glow.find("StartTime").set("value", f"{time:.6f}")
        glow.find("Length").set("value", f"{p['flashMs'] / 1000:.6f}")
        glow.find("Color").set("value", "(1.000000, 0.618000, 0.200000, 0.220000)")
        body.find("DynamicLightEvents").append(glow)
        particle = copy.deepcopy(self.spark)
        for tag, val in [
            ("EmitterLifeTime", "0.032"),
            ("Spawn/Amount", str(p["sparks"])),
            ("Spawn/Interval", "0.05"),
            ("DiffuseFactor", "1.85"),
            ("LifeTime", "(0.052, 0.110)"),
        ]:
            particle.find(".//" + tag).set("value", val)
        emitter = self.add(f"/Effect/Particle2/p9_{tier}.particleinfo2", particle)
        event = copy.deepcopy(self.light.find(".//ParticleEvents/item"))
        event.find("Filename").set("value", emitter)
        event.find("StartTime").set("value", f"{time:.6f}")
        body.find("ParticleEvents").append(event)
        body.find("Length").set("value", f"{time + 0.18:.6f}")
        ref = self.add(f"/Effect/Script/System/P9_{tier}_{key[1]}.effectInfo", base)
        self.cache[key] = ref
        return ref


def fingerprint(action):
    clone = copy.deepcopy(action)
    for effects in clone.findall("Effects"):
        for item in list(effects):
            if field(item, "FilePath").startswith("/Effect/Script/System/P9_"):
                effects.remove(item)
    return digest(ET.tostring(clone))


def compile_actions(data, effects):
    root = ET.fromstring(data)
    stats = {}
    entries = []
    if any("/Effect/Script/System/P9_" in node.get("value", "") for node in root.iter()):
        raise ValueError("build from a pristine action XML, not an installed overlay")
    before = fingerprint(root)
    for action in root.findall("Actions/item"):
        tier, labels = classify(action)
        cues, reason = markers(action, tier, labels)
        stats[reason] = stats.get(reason, 0) + 1
        for cue in cues:
            extra = ET.Element("item", {"type": "Apple::Sdb::EffectInfo"})
            for tag, value in [
                ("FilePath", effects.create(cue["layer"], cue["at"])),
                ("PositionType", "ACTOR"),
                ("DirectionType", "DEFAULT"),
                ("ScaleType", "ACTOR"),
                ("PauseWhenFreeze", "true"),
            ]:
                ET.SubElement(extra, tag, value=value)
            action.find("Effects").append(extra)
        entries.append(
            dict(
                action=field(action, "Id"),
                layer=tier,
                labels=labels,
                at=cues[0]["at"] if cues else None,
                markers=cues,
                reason=reason,
            )
        )
    raw = ET.tostring(root, encoding="utf8", xml_declaration=False)
    # Remove just our own elements, then require exact structural identity including original effects.
    rt = ET.fromstring(raw)
    for node in rt.findall("Actions/item/Effects"):
        for i in list(node):
            if field(i, "FilePath").startswith("/Effect/Script/System/P9_"):
                node.remove(i)
    if fingerprint(rt) != before:
        raise ValueError("state mutation")
    return raw, entries, stats


def build(root, out):
    files = sorted((root / "database_all_32_classes/Action/Player").glob("*.xml"))
    if len(files) != 32:
        raise ValueError("exactly 32 player tables required")
    fx = Effects(root / "fx_samples")
    rows = []
    flags = {}
    bindings = {}
    for f in files:
        data = f.read_bytes()
        result, items, stats = compile_actions(data, fx)
        if stats.get("eligible", 0) == 0:
            raise ValueError("no verified attachment: " + f.name)
        row = dict(
            name=f.stem, actions=len(items), stats=stats, before=digest(data), after=digest(result)
        )
        row["protected_fields_verified"] = True
        row["layers"] = {
            t: sum(m["layer"] == t for i in items for m in i["markers"]) for t in RULES["layers"]
        }
        rows.append(row)
        bindings[f.stem] = {
            "socket": "actor origin",
            "left": "water_step_walk",
            "right": "water_step_sprint",
            "landing": "water_impact_heavy",
            "actions": items,
        }
        flags["Common/Database/Action/Player/" + f.name] = (data, result)
    flags.update(fx.out)
    stage(out, flags)
    (out / "p9-actor-effects.json").write_bytes(js(bindings))
    (out / "p9-impact-audit.json").write_bytes(js(rows))
    return rows


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("kit", type=Path)
    p.add_argument("out", type=Path)
    a = p.parse_args()
    result = build(a.kit, a.out)
    print("classes", len(result), "attachments", sum(x["stats"]["eligible"] for x in result))
