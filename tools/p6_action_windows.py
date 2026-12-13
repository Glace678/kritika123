from collections import Counter, defaultdict
from decimal import Decimal as D
from pathlib import Path
from xml.parsers.expat import ExpatError

from combat_feel_overlay import XmlSource, fmt, val

MOVE_ROUTES = {
    "Dash": {"FastRun"},
    "Run": {"Run", "FastRun"},
    "ToRun": {"Run", "FastRun"},
    "Jump": {"JumpStart", "HighJumpStart"},
    "ToJumpDown": {"JumpDown"},
}
EVENTS = ("States", "StatesOnPvp", "Effects", "EffectsByClass", "Sounds", "Buffs", "BuffsOnPvp")
DEFAULT_FIELDS = {"ChangeTime", "Command", "UseDefaultTimeType", "UseGroupCommandType"}
WINDOW_FIELDS = {"ChangeTime", "Command", "EndTime", "StartTime", "UseGroupCommandType"}
DIRECT_FIELDS = {"ChangeTime", "Command", "EndTime", "StartTime", "NextActionId"}
PROJ_COLUMNS = (
    "Id, SkillIds, Duration, TimeToLive, ActionListId, DestroyActionId,"
    " ProjectileActionsWhenHit_ActionId"
)
PROJ_LIFES = {"duration", "timetolive", "pvp_duration", "pvp_timetolive"}


def finite(v):
    try:
        x = D(v)
        return x if x.is_finite() and abs(x) <= 1_000_000 else None
    except (TypeError, ValueError, ArithmeticError):
        return None


def cap_duration(values):
    seconds = [finite(v) for v in values if v is not None and v != ""]
    if not seconds or any(v is None or v < 0 for v in seconds):
        return None
    return max(seconds)


def scalar_values(node, path):
    return {n.get("value") for n in node.findall(path) if n.get("value")}


def import_projectiles(db, ids, lifetimes, crash):
    sql = (
        "SELECT " + PROJ_COLUMNS + ", ProjectileOverrideInfoOnPvp_Duration, "
        "ProjectileOverrideInfoOnPvp_TimeToLive, CollideWithProjectileInfo_CallbackScript FROM Projectile"
    )
    for pid, skills, duration, ttl, actionlist, destroy, onhit, pvp, pvpttl, callback in db.execute(sql):
        if not pid:
            continue
        ids[pid].update(k for k in (skills or "").split("|") if k)
        cap = (
            None
            if any((actionlist, destroy, onhit, callback))
            else cap_duration((duration, ttl, pvp, pvpttl))
        )
        lifetimes[pid].add(cap)
    for sid, level, pve in db.execute(
        "SELECT SkillId, SkillLevelRange, SuperArmorCrash FROM SuperArmorCrashOverrideInfo"
    ):
        crash[sid].add((str(level).replace(" ", ""), str(pve).lower()))


def loose_projectiles(loose, ids, lifetimes, authority, skipped):
    if not loose.is_dir():
        return
    for path in sorted(loose.rglob("*.xml")):
        if path.is_symlink():
            continue
        try:
            root = XmlSource(path.read_bytes()).root
        except (ExpatError, UnicodeError, ValueError) as exc:
            skipped.append(
                {
                    "file": path.relative_to(loose).as_posix(),
                    "error": str(exc),
                    "error_type": type(exc).__name__,
                    "line": getattr(exc, "lineno", None),
                    "column": getattr(exc, "offset", None),
                }
            )
            continue
        for p in root.findall(".//item[@type='Apple::Sdb::Projectile']"):
            pid = val(p, "Id")
            if not pid or pid in authority:
                continue
            ids[pid].update(scalar_values(p, "SkillIds/item"))
            has_child = any(
                p.find(k) is not None
                for k in (
                    "ActionListId",
                    "DestroyActionId",
                    "ProjectileActionsWhenHit",
                    "CollideWithProjectileInfo",
                )
            )
            fields = [
                val(p, k)
                for k in (
                    "Duration",
                    "TimeToLive",
                    "ProjectileOverrideInfoOnPvp/Duration",
                    "ProjectileOverrideInfoOnPvp/TimeToLive",
                )
            ]
            lifetimes[pid].add(None if has_child else cap_duration(fields))


def command_groups(root):
    choices = {}
    repeated = set()
    for row in root.findall(".//ActionGroups/item"):
        name = val(row, "NewCommand")
        if not name:
            continue
        if name in choices:
            repeated.add(name)
        options = row.findall("CommandGroups/item")
        routes = [(val(r, "Command"), val(r, "NextActionId")) for r in options]
        if not routes or any(
            len(r) != 2 or {n.tag for n in r} != {"Command", "NextActionId"} for r in options
        ):
            choices[name] = ()  # A conditional skill route shares this gate; do not advance it.
        elif all(end in MOVE_ROUTES.get(cmd, ()) for cmd, end in routes):
            choices[name] = tuple(routes)
        else:
            choices[name] = ()
    return {name: routes for name, routes in choices.items() if name not in repeated}


def numeric_attribute(row, name, missing=None):
    items = row.findall(name)
    if not items:
        return missing
    return finite(items[0].get("value")) if len(items) == 1 else None


def event_end(name, row, projectiles):
    state = val(row, "Id", "")
    if any(
        row.findall(t) and numeric_attribute(row, t) is None
        for t in ("StartTime", "EndTime", "Time", "Duration")
    ):
        return None, name + "_invalid_time"
    start = numeric_attribute(row, "StartTime", numeric_attribute(row, "Time"))
    end = numeric_attribute(row, "EndTime")
    duration = numeric_attribute(row, "Duration")
    if name.startswith("States") and state == "SetStance" and (start, end) == (D(-1), D(-1)):
        # Entry-bound stance declaration, not a hit or motion window.
        if scalar_values(row, "Params/item/key") == {"StanceType"}:
            return D(0), ""
    if start is None or start < 0 or end is not None and end < -1 or duration is not None and duration < 0:
        return None, name + "_unbounded"
    if end is not None and end >= 0 and end < start:
        return None, name + "_bad_range"
    if name.startswith("States") and "Projectile" in state:
        if state != "CreateProjectile":
            return None, "indirect_projectile"
        keys = [val(r, "value") for r in row.findall("Params/item") if val(r, "key") == "ProjectileId"]
        if len(keys) != 1 or keys[0] not in projectiles or projectiles[keys[0]] is None:
            return None, "projectile_lifetime_unproven"
        return max(start + projectiles[keys[0]], end if end is not None else start), ""
    if name.startswith("States") and (
        not state or any(v in state for v in ("Script", "ChangeAction", "Bind", "Moving", "Warp", "Summon"))
    ):
        return None, "state_behavior_unproven"
    if end is None or end < 0:
        if duration is None:
            return None, name + "_unbounded"
        end = start + duration
    return max(end, start + (duration or D(0))), ""


def clip_tail(clip, projectiles):
    tail = D(0)
    for g in EVENTS:
        node = clip.find(g)
        if node is None:
            continue
        if any(r.tag != "item" for r in node):
            return None, g + "_unknown_layout"
        for r in node:
            end, reason = event_end(g, r, projectiles)
            if reason:
                return None, reason
            tail = max(end, tail)
    return tail, ""


def timing(link, groups):
    command = val(link, "Command")
    fields = {n.tag for n in link}
    if len(fields) != len(link):
        return None, (), "duplicate_link_fields"
    if val(link, "UseGroupCommandType") == "true":
        routes = groups.get(command)
        if not routes:
            return None, (), "mixed_or_unknown_group"
        if fields == DEFAULT_FIELDS and val(link, "UseDefaultTimeType") == "true":
            return "ChangeTime", routes, ""
        if fields == WINDOW_FIELDS:
            return "StartTime", routes, ""
    elif fields == DIRECT_FIELDS and val(link, "NextActionId") in MOVE_ROUTES.get(command, ()):
        return "StartTime", ((command, val(link, "NextActionId")),), ""
    else:
        return None, (), "not_a_proven_movement_link"
    return None, (), "unknown_window_shape"


def explicit_window(link, old):
    end = numeric_attribute(link, "EndTime")
    change = numeric_attribute(link, "ChangeTime")
    return (
        end is not None
        and change is not None
        and (end == -1 or end >= old)
        and (change == -1 or change >= old and (end == -1 or change <= end))
    )


def movement_defined(clip):
    if any(len(t) for t in clip.findall("JumpInfos") + clip.findall("EnforcedDirectionPeriods")):
        return True
    move = clip.find("AnimationDrivenMoving")
    if move is None:
        return False
    return bool(
        len(move) == 0
        or set(n.tag for n in move) - {"HorizontalMove", "VerticalMove"}
        or any(n.get("value") != "false" for n in move)
    )


def select_edit(link, clip, movement, selected, field, rules, projectiles):
    length = numeric_attribute(clip, "PlayTime")
    old = numeric_attribute(link, field)
    if length is None or old is None or not D(0) < old <= length:
        return None, "native_sentinel_or_range"
    if field == "StartTime" and not explicit_window(link, old):
        return None, "explicit_order_unproven"
    if movement:
        return None, "forced_animation_movement"
    delta = D(rules["cancelAdvanceByTierSeconds"][selected])
    guard = D(rules["tailGuardSeconds"])
    if not D(".020") <= delta <= D(".035") or guard < D(".080"):
        raise ValueError("unsafe cancellation policy")
    new = old - delta
    if not D(rules["earliestFraction"]) * length <= new < old:
        return None, "earliest_fraction"
    tail, reason = clip_tail(clip, projectiles)
    if reason:
        return None, reason
    if new < tail + guard:
        return None, "gameplay_tail_guard"
    return (old, new, tail), ""


def verify_window_replacements(doc, replacements):
    if replacements:
        parsed = XmlSource(doc.finish(), True)
        b = list(parsed.root.iter())
        a = list(doc.root.iter())
        if len(a) != len(b):
            raise ValueError("action tree structure changed")
        for before, after in zip(a, b):
            expected = dict(before.attrib)
            if before in replacements:
                expected["value"] = replacements[before]
            if (
                before.tag != after.tag
                or expected != after.attrib
                or before.text != after.text
                or before.tail != after.tail
                or len(before) != len(after)
            ):
                raise ValueError("non-window action field changed")


def safe_transitions(doc, active, tiers, rules, groups, projectiles):
    actions = {val(r, "Id"): r for r in doc.root.findall("Actions/item")}
    counts = Counter()
    edits = []
    replacements = {}

    def command_items():
        result = []
        for s in ("ActionCommands", "OverrideCommands"):
            for p in doc.root.findall(s + "/item"):
                result.append(p)
        return result

    for cmd in command_items():
        aid = val(cmd, "Id")
        clip = actions.get(aid)
        for index, link in enumerate(cmd.findall("LinkedActions/item")):
            field, routes, reason = timing(link, groups)
            if reason:
                counts[reason] += 1
                continue
            if clip is None or aid not in active:
                counts["not_data_linked_active"] += 1
                continue
            tier = tiers.get(aid, "Core")
            plan, reason = select_edit(link, clip, movement_defined(clip), tier, field, rules, projectiles)
            if reason:
                counts[reason] += 1
                continue
            old, new, tail = plan
            node = link.find(field)
            replacements[node] = fmt(new)
            edits.append(
                {
                    "action_id": aid,
                    "command": val(link, "Command"),
                    "ordinal_in_link_list": index,
                    "field": field,
                    "old_ms": float(old * 1000),
                    "new_ms": float(new * 1000),
                    "tail_ms": float(tail * 1000),
                    "tier": tier,
                    "routes": [list(route) for route in routes],
                }
            )
    for n, v in replacements.items():
        doc.change(n, v)
    verify_window_replacements(doc, replacements)
    return edits, dict(counts)
