"""Build small byte-preserving edits from an owner's local Kritika resource files."""

import collections
from decimal import Decimal, InvalidOperation
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
from xml.parsers import expat
import xml.etree.ElementTree as ET

REPO = Path(__file__).resolve().parent.parent
DB = "Common/Database"
ACTION = DB + "/Action/Player"
SHAKE = "AppleMain/Effect/CameraShake"
SCRIPT = "Common/Script"
CONSTANTS = SCRIPT + "/Constants.lua"
FREEZE = SCRIPT + "/States/HitFreezeForProjectile.lua"
DIFFICULTIES = ("NORMAL", "CHALLENGE", "MASTER", "HELL", "HERO")
GAUGES = ("ArmorGaugeInfo", "ToughnessGaugeInfo", "NpcGaugeUnitValueByLevelInfo")
CAMERA = ("CameraMoveInfo", "CameraEffectInfo", "AoeVisualInfo")
ACTION_RANGE = ("StartTime", "EndTime")
UNMODIFIED = (
    "ChangeTime",
    "AnimationPath",
    "PlayTime",
    "AttackPowerRate",
    "HorizontalMove",
    "VerticalMove",
    "LinkedSkills",
    "Effects",
    "Buffs",
)
ACTION_KINDS = ("Light", "Heavy", "Core", "Ultimate", "Dash/Evade", "Unclassified")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def json_bytes(data):
    return (json.dumps(data, indent=2, ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8")


def decimal(value):
    try:
        result = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError("invalid number: " + str(value)) from exc
    if not result.is_finite():
        raise ValueError("non-finite value")
    return result


def fmt(number):
    return format(number.normalize(), "f")


def bound(value, low, high):
    value = decimal(value)
    if not decimal(low) <= value <= decimal(high):
        raise ValueError("number outside authoring bounds: " + str(value))
    return value


def val(parent, name, default=None):
    node = parent.find(name)
    return default if node is None else node.attrib.get("value", default)


def no_dtd(*unused):
    raise ValueError("DTD and external XML entities are not supported")


class XmlSource:
    def __init__(self, raw, require_utf16=False):
        self.raw = raw
        utf16 = raw.startswith(b"\xff\xfe")
        if require_utf16 and not utf16:
            raise ValueError("missing UTF-16LE BOM")
        self.encoding = "utf-16-le" if utf16 else "utf-8"
        self.ends = ">".encode(self.encoding)
        self.edits = {}
        parser = expat.ParserCreate()
        offsets = []
        parser.StartDoctypeDeclHandler = no_dtd
        parser.ExternalEntityRefHandler = no_dtd
        parser.StartElementHandler = lambda name, attrs: offsets.append(parser.CurrentByteIndex)
        parser.Parse(raw, True)
        self.root = ET.fromstring(raw)
        if len(offsets) != sum(1 for _ in self.root.iter()):
            raise ValueError("XML tag/source mismatch")
        self.offsets = dict(zip(self.root.iter(), offsets))

    def change(self, node, replacement):
        start = self.offsets[node]
        step = len(self.ends)
        end = self.raw.find(self.ends, start)
        while end >= 0 and (end - start) % step:
            end = self.raw.find(self.ends, end + 1)
        if end < 0:
            raise ValueError("XML start tag not terminated")
        source = self.raw[start : end + step].decode(self.encoding)
        match = re.search(r"""\bvalue\s*=\s*(["'])([^"'<>]*)\1""", source)
        if not match or match[2] != node.get("value"):
            raise ValueError("unproven raw value span for " + node.tag)
        lo = start + len(source[: match.start(2)].encode(self.encoding))
        hi = start + len(source[: match.end(2)].encode(self.encoding))
        if (lo, hi) in self.edits:
            raise ValueError("duplicate XML edit")
        self.edits[lo, hi] = replacement.encode(self.encoding)

    def finish(self):
        parts = []
        previous = 0
        for (start, end), content in sorted(self.edits.items()):
            if start < previous:
                raise ValueError("overlapping XML edits")
            parts.extend((self.raw[previous:start], content))
            previous = end
        parts.append(self.raw[previous:])
        return b"".join(parts)


def parse_rules(path):
    rules = json.loads(path.read_text(encoding="utf-8"))
    if set(rules) != {"version", "preset", "camera", "cancel", "freeze", "ai"} or rules["version"] != 1:
        raise ValueError("unknown rules contract")
    if not re.fullmatch("[a-z0-9_-]+", rules["preset"]):
        raise ValueError("invalid preset")
    if len(rules["camera"]) != 4:
        raise ValueError("camera policy requires four tiers")
    previous = Decimal(0)
    for t in rules["camera"]:
        if set(t) != {"maxOriginalAmplitude", "gain", "maxAmplitude", "maxHz"}:
            raise ValueError("unsupported camera fields")
        high = bound(t["maxOriginalAmplitude"], "0.01", "2")
        if high <= previous:
            raise ValueError("camera tiers must be ordered")
        previous = high
        bound(t["gain"], "0.1", "1")
        bound(t["maxAmplitude"], "0.005", "1")
        bound(t["maxHz"], "5", "20")
    ai = rules["ai"]
    if set(ai) != {
        "AI_ACTIONFAILDELAY",
        "AI_ATTACKINTERVALREDUCERATE",
        "AI_CLOSE_ACTIONDELAYBONUS",
        "AI_CLOSE_IDLEACTIONCHANCE",
    }:
        raise ValueError("AI edits must name exactly the verified constants")
    bound(ai["AI_ACTIONFAILDELAY"], "0.45", "0.8")
    for key, limits in {
        "AI_ATTACKINTERVALREDUCERATE": ("0.9", "1.5"),
        "AI_CLOSE_ACTIONDELAYBONUS": ("0.9", "1.3"),
        "AI_CLOSE_IDLEACTIONCHANCE": ("0.25", "0.75"),
    }.items():
        row = ai[key]
        if len(row) != len(DIFFICULTIES) or sorted(map(decimal, row)) != list(map(decimal, row)):
            raise ValueError("wrong difficulty curve: " + key)
        for x in row:
            bound(x, *limits)
    return rules


def action_kind(actionid):
    # Advisory name clusters only; never treat a cluster as a mechanical/cooldown fact.
    if re.search(r"dash|(?:emergency|shadow)escape|(?:back|front|foot)step|dodge", actionid, re.I):
        return "Dash/Evade"
    if re.search(r"ultimate|awake|awakening|_ex(?:_|$)|finish(?:er|$)", actionid, re.I):
        return "Ultimate"
    if re.search(r"normalatk|normalattack|atk_[abc]+$", actionid, re.I):
        return "Light"
    if re.search(r"heavy|slam|smash|guardbreak|earthquake", actionid, re.I):
        return "Heavy"
    if re.search(r"^(?:stand|jump|run|idle|hit|down|victory|die)|passive", actionid, re.I):
        return "Unclassified"
    return "Core"


def ranges(root):
    invalid = collections.Counter()
    total = sentinel = 0
    for node in root.iter():
        a, b = (val(node, n) for n in ACTION_RANGE)
        if a is None or b is None:
            continue
        total += 1
        if a == "" or b == "":
            invalid[(node.get("type", ""), a, b)] += 1
            continue
        left, right = decimal(a), decimal(b)
        if -1 in (left, right):
            sentinel += 1
        elif left > right:
            invalid[(node.get("type", ""), a, b)] += 1
    return total, sentinel, invalid


def action_rows(root):
    def command_rows():
        result = []
        for section in ("ActionCommands", "OverrideCommands"):
            for p in root.findall(section + "/item"):
                result.append(p)
        return result

    return command_rows()


def cancel_windows(root, rules, filename):
    actions = {val(p, "Id"): p for p in root.findall("Actions/item") if val(p, "Id")}
    applied = []
    counts = collections.Counter(action_kind(k) for k in actions)
    for rule in rules:
        if rule["file"] != filename:
            continue
        if set(rule) != {"file", "action", "command", "nextAction", "oldSeconds", "newSeconds"}:
            raise ValueError("invalid cancel edit rule")

        def matching_links():
            result = []
            for row in action_rows(root):
                if val(row, "Id") == rule["action"]:
                    for link in row.findall("LinkedActions/item"):
                        if (
                            val(link, "Command") == rule["command"]
                            and val(link, "NextActionId") == rule["nextAction"]
                        ):
                            result.append(link)
            return result

        candidates = matching_links()
        act = actions.get(rule["action"])
        if (
            len(candidates) != 1
            or act is None
            or rule["command"] != "Dash"
            or rule["nextAction"] != "FastRun"
        ):
            raise ValueError("explicit dash transition cannot be proved")
        link = candidates[0]
        if set(c.tag for c in link) != {"Command", "NextActionId", "StartTime", "EndTime", "ChangeTime"}:
            raise ValueError("cancel transition includes unreviewed conditions")
        old, new = (decimal(rule[n]) for n in ("oldSeconds", "newSeconds"))
        if (
            decimal(val(link, "StartTime")) != old
            or val(link, "EndTime") != "-1"
            or val(link, "ChangeTime") != "-1"
        ):
            raise ValueError("cancel transition has drifted")
        if not 0 < new < old <= decimal(val(act, "PlayTime")) or old - new > Decimal("0.04"):
            raise ValueError("cancel change exceeds 40 ms window")
        # The verified baseline transition only uses entry-bound projectile states.
        for state in list(act.findall("States/item")) + list(act.findall("StatesOnPvp/item")):
            if "Projectile" in val(state, "Id", "") and val(state, "StartTime") != "-1":
                raise ValueError("explicit projectile interval found on candidate dash clip")
        applied.append((link.find("StartTime"), fmt(new)))
    return counts, applied


def shake(raw, policy):
    doc = XmlSource(raw, True)
    body = doc.root.find("CameraShakeData")
    if body is None or {e.tag for e in body} != {"Amplitude", "Frequency", "Distance"}:
        raise ValueError("unexpected native CameraShake schema")
    match = re.fullmatch(r"\(\s*([^,]+),\s*([^,]+)\)", val(body, "Amplitude", ""))
    if not match:
        raise ValueError("unexpected base amplitude")
    vector = tuple(decimal(g) for g in match.groups())
    peak = max(abs(a) for a in vector)
    original_hz = bound(val(body, "Frequency"), "0", "100")
    tiers = [i for i, t in enumerate(policy) if peak <= decimal(t["maxOriginalAmplitude"])]
    if not tiers:
        raise ValueError("camera amplitude exceeds reviewed baseline")
    tier = tiers[0]
    selected = policy[tier]
    gain = min(decimal(selected["gain"]), decimal(selected["maxAmplitude"]) / peak) if peak else Decimal(0)
    values = tuple(a * gain for a in vector)
    frequency = min(original_hz, decimal(selected["maxHz"]))
    doc.change(body.find("Amplitude"), "(" + ", ".join(f"{a:.6f}" for a in values) + ")")
    doc.change(body.find("Frequency"), f"{frequency:.6f}")
    return doc.finish(), tier


def tune_ai(raw, policy):
    changes = {"AI_ACTIONFAILDELAY": policy["AI_ACTIONFAILDELAY"]}
    for family in sorted(set(policy) - {"AI_ACTIONFAILDELAY"}):
        changes.update({family + "_" + d: a for d, a in zip(DIFFICULTIES, policy[family])})
    audited = {}
    for name, new in sorted(changes.items()):
        pat = rb"(?m)(^[\t ]*" + name.encode() + rb"[\t ]*=[\t ]*)([0-9]+(?:\.[0-9]+)?)(?=[\t ;\r\n]|$)"
        hits = list(re.finditer(pat, raw))
        if len(hits) != 1:
            raise ValueError("missing or duplicated AI constant: " + name)
        found = hits[0]
        audited[name] = [found[2].decode("ascii"), str(new)]
        raw = raw[: found.start(2)] + str(new).encode("ascii") + raw[found.end(2) :]
    return raw, audited


def freeze(raw, policy):
    if set(policy) != {"maxRetriggerCooldownSeconds", "durationCaps", "minimumPlaySpeed"}:
        raise ValueError("unknown freeze policy field")
    cooldown = bound(policy["maxRetriggerCooldownSeconds"], "0.02", "0.1")
    speed = bound(policy["minimumPlaySpeed"], "0.03", "0.15")
    tiers = []
    for threshold, cap in policy["durationCaps"]:
        threshold, cap = bound(threshold, "0.02", "10"), bound(cap, "0.01", "0.1")
        if cap > threshold or tiers and (threshold <= tiers[-1][0] or cap <= tiers[-1][1]):
            raise ValueError("invalid freeze thresholds")
        tiers.append((threshold, cap))
    if len(tiers) != 4:
        raise ValueError("four freeze tiers are required")
    stamp = "function HitFreezeForProjectile_OnUpdate(dt, actor, state, stage)"
    encoding = raw.decode("ascii")
    if encoding.count(stamp) != 1 or sha(raw) != LEGACY_FREEZE_SHA:
        raise ValueError("the verified native freeze-state file has changed")
    prefix = encoding[: encoding.index(stamp)]
    code = (REPO / "config/combat-feel-hit-freeze.lua").read_text(encoding="ascii")
    pairs = "{" + ", ".join("{" + fmt(t) + ", " + fmt(c) + "}" for t, c in tiers) + "}"
    code = (
        code.replace("__DURATION_CAPS__", pairs)
        .replace("__SPEED_MIN__", fmt(speed))
        .replace("__COOLDOWN__", fmt(cooldown))
    )
    if "\r\n" in prefix:
        code = code.replace("\n", "\r\n")
    return (prefix + code).encode("ascii")


LEGACY_FREEZE_SHA = "fc5574f1e478c268d4588d857e52ebe678892cac966ab8951a6a63ed67036fab"


def path_for(relative):
    # Never allow a manifest to reach unrelated player configuration, formulas or saves.
    p = PurePosixPath(relative)
    if (
        p.as_posix() != relative
        or p.is_absolute()
        or any(not re.fullmatch(r"[A-Za-z0-9_.-]+", x) or x in (".", "..") for x in p.parts)
    ):
        raise ValueError("unsafe overlay path: " + relative)
    if relative not in (CONSTANTS, FREEZE) and not (
        str(p.parent) == ACTION
        and p.suffix == ".xml"
        or str(p.parent) == SHAKE
        and p.suffix == ".camerashakeinfo"
    ):
        raise ValueError("path outside combat-feel ownership: " + relative)
    return p


def verify_action_rewrites(source, classes, rules, changes, report):
    matched = 0
    for f in classes:
        raw = f.read_bytes()
        actual = XmlSource(raw, True)
        aid = actual.root.find("Id")
        if (
            aid is None
            or not aid.get("value")
            or actual.root.find("Actions") is None
            or actual.root.find("ActionCommands") is None
            or actual.root.find("OverrideCommands") is None
        ):
            raise ValueError("unknown action table shape: " + f.name)
        counts, edits = cancel_windows(actual.root, rules["cancel"], f.name)
        total, sentinel, invalid = ranges(actual.root)
        for node, value in edits:
            actual.change(node, value)
        updated = actual.finish()
        if edits:
            parsed = XmlSource(updated, True).root
            if ranges(parsed) != (total, sentinel, invalid):
                raise ValueError("changed native ranges or introduced a reverse interval")
            for tag in UNMODIFIED:
                if [ET.tostring(e) for e in actual.root.iter(tag)] != [
                    ET.tostring(e) for e in parsed.iter(tag)
                ]:
                    raise ValueError("unrelated combat field changed: " + tag)
            changes[f.relative_to(source).as_posix()] = (raw, updated)
            matched += len(edits)
        report["actions"][f.name] = {
            "rootClass": aid.get("value"),
            "types": dict(counts),
            "commandRows": len(action_rows(actual.root)),
            "timedPairs": total,
            "nativeSentinelPairs": sentinel,
            "preexistingReversedRanges": sum(invalid.values()),
        }
    return matched


def build(source, rules):
    classes = sorted((source / ACTION).glob("*.xml"))
    cameras = sorted((source / SHAKE).glob("*.camerashakeinfo"))
    if len(classes) != 32 or len(cameras) != 34:
        raise ValueError("expected 32 native action tables and 34 camera assets")
    groups = XmlSource((source / DB / "ActionCommandGroup.xml").read_bytes(), True).root
    if groups.find("ActionCommandGroup/ActionGroups") is None:
        raise ValueError("native command group table not found")
    context = {
        kind: len(XmlSource((source / DB / (kind + ".xml")).read_bytes()).root.findall(".//item"))
        for kind in CAMERA + GAUGES
    }
    changes = {}
    report = {
        "version": 1,
        "preset": rules["preset"],
        "actions": {},
        "cameraTiers": [0] * 4,
        "contextTableItems": context,
        "commandGroups": len(groups.findall("ActionCommandGroup/ActionGroups/item")),
        "evidence": {
            "camera": "amplitude/frequency only; native envelope reset unverified",
            "classification": "advisory ID clusters, not mechanically verified tags",
        },
    }
    matched = verify_action_rewrites(source, classes, rules, changes, report)
    if matched != len(rules["cancel"]):
        raise ValueError("declared cancel rule was not resolved")
    for f in cameras:
        raw = f.read_bytes()
        tuned, tier = shake(raw, rules["camera"])
        changes[f.relative_to(source).as_posix()] = (raw, tuned)
        report["cameraTiers"][tier] += 1
    raw = (source / CONSTANTS).read_bytes()
    tuned, report["aiChanges"] = tune_ai(raw, rules["ai"])
    changes[CONSTANTS] = (raw, tuned)
    raw = (source / FREEZE).read_bytes()
    changes[FREEZE] = (raw, freeze(raw, rules["freeze"]))
    return changes, report
