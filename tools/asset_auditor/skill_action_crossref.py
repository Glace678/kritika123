#!/usr/bin/env python3
# 【模块职责】统一执行客户端 Turbo 动作清单、DBList、打击感包络、动作图谱与服务端目录的只读跨仓审计。
# 【上游入口与下游输出】只读消费客户端 Database/config 与服务端源码/离线目录/SQLite，输出三张差分清表与退出码。
# 【线程模型与不变量】纯 Python 3 标准库无状态只读校验，严禁修改任何输入文件；默认基线锁仅豁免 7 项存量卫生偏差。
# 【安全修改指南】修改规则后须运行 test_l194_skill_action_crossref.py、真实主干零误报及 L171/L172 回归。
from __future__ import annotations
import argparse, csv, json, re, sqlite3, sys
from collections import Counter, namedtuple
from decimal import Decimal as D, InvalidOperation
from pathlib import Path
import xml.parsers.expat as expat
XML_DECL_RE = re.compile(r"^\s*<\?xml\b[^?]*\?>\s*", re.IGNORECASE | re.DOTALL)
DB_REL, P_ACT = "kritika_test/fast_overlay_turbo/Database", "/Database/Action/"
ACT_REL, OVR_REL = f"{DB_REL}/ActionCommandList_Turbo.xml", f"{DB_REL}/OverrideCommandList_Turbo.xml"
DBL_REL, TW, DT = f"{DB_REL}/DBList.xml", "TRAILING_WHITESPACE", "DBLIST_DUPLICATE_TAG"
REQ_DB = ("ActionListFilePath", "ActionCommandListFilePath", "OverrideCommandListFilePath",
          "SkillListFilePath", "ClassListFilePath")
RUCHIA = f"{P_ACT}Projectile/NpcProjectile/BossNpc/Projectile_RgRd05_Ruchia.xml"
BASELINE_LOCK = frozenset({*((ACT_REL, TW, f"{P_ACT}Player/{c}.xml|{c.upper()}") for c in ("GalaxyLord",
    "BlackLord", "Fighter")), (ACT_REL, TW, RUCHIA), (OVR_REL, TW, RUCHIA),
    (DBL_REL, DT, "BattleExpTablePath:2"), (DBL_REL, DT, "PreventLeaveInfoPath:2")})
CATS = {"c": "orphan_client_actions", "s": "orphan_server_actions", "d": "parameter_drift"}
XmlNode = namedtuple("XmlNode", "tag attrib line col idx text kids")
ActRec = namedtuple("ActRec", "aid owner fam file line col idx par ovr nxt pt sd at")
_jline = lambda t, n: next((i for i, l in enumerate(t.splitlines(), 1) if n and n in l), 1)
_srv = lambda s="none", a=False: {"src": s, "auth": a, "res": {}, "actions": {}, "skills": {}, "diags": []}
_aname = lambda p, i: (p.strip().rstrip("/").rsplit("/", 1)[-1].removesuffix(".xml")
                       or (f"item[{i}]" if i is not None else "<empty>"))
def item_hash_32(key: str) -> int:
    if not key:
        raise ValueError("Missing item definition id")
    num = 0
    for ch in key.split("\x00", 1)[0]:
        num = (num * 65599 + ord(ch)) & 0xFFFFFFFF
    return num - 0x100000000 if num >= 0x80000000 else num
def _err(ds: list, code: str, cat: str, fam: str, f: str, loc: tuple, act: str, msg: str, fp: str = "") -> None:
    ds.append({"code": code, "severity": "blocking", "category": CATS[cat], "family": fam,
               "file": f, "line": loc[0], "column": loc[1], "item_index": loc[2],
               "action_name": act, "message": msg, "fingerprint_key": fp or act})
def _dec(raw: object) -> D | None:
    try:
        v = None if isinstance(raw, bool) or raw is None else D(str(raw).strip())
        return v if v is not None and v.is_finite() else None
    except InvalidOperation:
        return None
def _fam(res: str, cls: str = "") -> str:
    pts = [p for p in res.replace("\\", "/").split("/") if p]
    if cls or "Player" in pts:
        return (cls or Path(res).stem).upper()
    m = {"Servant": "SERVANT", "Vehicle": "VEHICLE", "Projectile": "PROJECTILE"}
    return "TRANSFORMATION" if "MonsterTransformation" in pts else next((m[p] for p in pts if p in m), "COMMON")
def parse_xml_with_locations(raw: bytes) -> XmlNode:
    if b"<!DOCTYPE" in raw.replace(b"\x00", b"").upper():
        raise ValueError("DTD declarations are forbidden in XML")
    dec = raw.decode("utf-16") if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else raw.decode("utf-8-sig")
    p, stk, cnt, roots = expat.ParserCreate(), [], [0], []
    def on_s(name: str, attrs: dict[str, str]) -> None:
        cnt[-1] += 1
        stk.append([name, dict(attrs), p.CurrentLineNumber, p.CurrentColumnNumber, cnt[-1], [], []])
        cnt.append(0)
    def on_e(_name: str) -> None:
        cnt.pop()
        f = stk.pop()
        (stk[-1][6] if stk else roots).append(XmlNode(*f[:5], "".join(f[5]).strip(), tuple(f[6])))
    p.StartElementHandler, p.EndElementHandler = on_s, on_e
    p.CharacterDataHandler = lambda d: stk[-1][5].append(d) if stk else None
    p.Parse(XML_DECL_RE.sub("", dec, count=1).encode("utf-8"), True)
    return roots[0]
def _read_xml(path: Path, rel: str, fam: str, ds: list) -> XmlNode | None:
    try:
        return parse_xml_with_locations(path.read_bytes())
    except (expat.ExpatError, UnicodeDecodeError, ValueError, OSError, IndexError) as exc:
        _err(ds, "XML_PARSE_ERROR", "d", fam, rel, (1, 0, None), path.name, str(exc))
        return None
def _load_json(path: Path, rel: str, ds: list) -> tuple[dict | None, str]:
    if not path.is_file():
        return None, ""
    try:
        txt = path.read_text(encoding="utf-8")
        data = json.loads(txt)
        return (data if isinstance(data, dict) else None), txt
    except (OSError, json.JSONDecodeError) as exc:
        _err(ds, "JSON_PARSE_ERROR", "d", "COMBAT_FEEL", rel, (1, 0, None), path.name, str(exc))
        return None, ""
def _parse_manifest(xml_path: Path, rel: str, tag: str, prefix: str, allow_pipe: bool,
                    ds: list, *, req_type: bool = False) -> tuple[dict, list, int, dict]:
    ent, ordered, cmap, mt, root = {}, [], {}, 0, _read_xml(xml_path, rel, "XML", ds)
    lists = [n for n in ([root, *root.kids] if root else []) if n.tag == tag]
    if root and not lists:
        _err(ds, "MISSING_CONTAINER", "d", "XML", rel, (root.line, root.col, None), tag, f"No <{tag}>")
    items, seen = ([c for c in lists[0].kids if c.tag == "item"] if lists else []), {}
    if lists and req_type and tag == "SkillList" and not items:
        _err(ds, "EMPTY_SKILL_MANIFEST", "d", "SKILL", rel, (lists[0].line, lists[0].col, 0), tag, "Empty")
    for it in items:
        mt += int(it.attrib.get("type") != "resource")
        raw, loc = it.attrib.get("value", ""), (it.line, it.col, it.idx)
        st, parts = raw.strip(), raw.strip().split("|", 1)
        ps, cls = parts[0].strip(), (parts[1].strip() if len(parts) == 2 else "")
        act, fam = _aname(ps, it.idx), _fam(ps, cls)
        if raw != st and st:
            _err(ds, TW, "d", fam, rel, loc, act, f"Whitespace: {raw!r}", st)
        if req_type and it.attrib.get("type") != "resource":
            _err(ds, "SERVER_MANIFEST_CONTRACT", "d", fam, rel, loc, act, f"No type='resource': {raw!r}")
        bad = ((not allow_pipe and "|" in raw) or (len(parts) == 2 and (not ps or not cls or "|" in parts[1]))
               or not st or "\\" in ps or ".." in ps or not ps.startswith(prefix) or not ps.endswith(".xml"))
        if bad:
            code = "SERVER_MANIFEST_CONTRACT" if req_type else "INVALID_ACTION_PATH"
            _err(ds, code, "d", fam, rel, loc, act, raw)
            continue
        ordered.append((ps, fam, it))
        if cls:
            cmap[ps] = cls
        if ps.lower() in seen:
            _err(ds, "DUPLICATE_ACTION_ID", "c", fam, rel, loc, act, f"Dup {ps!r}")
        else:
            seen[ps.lower()], ent[ps] = it, (ps, fam, it)
    return ent, ordered, mt, cmap
def _audit_dblist(db_dir: Path, snap: dict) -> None:
    dbl = db_dir / "DBList.xml"
    root = _read_xml(dbl, DBL_REL, "DBLIST", snap["diags"]) if dbl.is_file() else None
    lists = [c for c in root.kids if c.tag == "DatabaseList"] if root else []
    tags, by_tag, ds = (list(lists[0].kids) if lists else []), {}, snap["diags"]
    for n in tags:
        by_tag.setdefault(n.tag, []).append(n)
        raw, val = n.attrib.get("value", ""), n.attrib.get("value", "").strip()
        if not val or raw != val or ".." in val or "\\" in val or not val.startswith("/Database/"):
            _err(ds, "DBLIST_INVALID_PATH", "d", "DBLIST", DBL_REL, (n.line, n.col, n.idx), n.tag, raw)
    for tag, cnt in sorted(Counter(n.tag for n in tags).items()):
        if cnt > 1:
            s, r = by_tag[tag][1], tag in REQ_DB
            code = "DBLIST_DUPLICATE_REQUIRED_KEY" if r else DT
            fp = tag if r else f"{tag}:{cnt}"
            _err(ds, code, "d", "DBLIST", DBL_REL, (s.line, s.col, s.idx), tag, f"Dup({cnt}x)", fp)
    for key in (REQ_DB if lists else ()):
        if not by_tag.get(key):
            _err(ds, "DBLIST_MISSING_REQUIRED_KEY", "c", "DBLIST", DBL_REL, (1, 0, 0), key, f"No <{key}>")
            continue
        n0 = by_tag[key][0]
        val = n0.attrib.get("value", "").strip()
        if val.endswith("_Turbo.xml") and not (db_dir.parent / val.lstrip("/")).is_file():
            _err(ds, "DANGLING_ACTION_REF", "c", "DBLIST", DBL_REL, (n0.line, n0.col, n0.idx), key, val)
    snap["dblist_entries"] = len(tags)
def _rec_map(row: dict, owner: str, fam: str, rel: str, loc: tuple) -> ActRec:
    g = lambda *ks: next((str(row[k]).strip() for k in ks if row.get(k) not in (None, "")), "")
    return ActRec(g("Id", "id", "action", "action_id"), owner, fam, rel, *loc,
                  g("ParentActionId", "parent", "Parent"), g("OverrideActionId", "override", "Override"),
                  g("NextActionId", "next", "next_action"), g("PlayTime", "play_time"),
                  g("SpeedDependency", "speed_dependency"), g("ActionType", "action_type"))
def _read_table(path: Path, ds: list, sections: tuple = ()) -> list[tuple[int, dict]]:
    try:
        if path.suffix.lower() == ".csv":
            with path.open("r", encoding="utf-8-sig", newline="") as fh:
                return [(i + 2, dict(r)) for i, r in enumerate(csv.DictReader(fh))]
        txt = path.read_text(encoding="utf-8-sig")
        raw = json.loads(txt)
    except (OSError, json.JSONDecodeError, csv.Error) as exc:
        _err(ds, "CATALOG_PARSE_ERROR", "d", "SERVER", path.name, (1, 0, None), path.name, str(exc))
        return []
    flat = [x for x in raw if isinstance(x, dict)] if isinstance(raw, list) else []
    for sec, knd in (sections if isinstance(raw, dict) else ()):
        flat.extend({"kind": knd, **e} for e in raw.get(sec, []) if isinstance(e, dict))
    return [(_jline(txt, str(e.get("action_id") or e.get("skill_id") or e.get("resource") or e.get("id") or "")),
             e) for e in flat]
def _xml_recs(p: Path, rel: str, fam: str, ds: list) -> list[ActRec]:
    root = _read_xml(p, rel, fam, ds)
    stk, out = ([root] if root else []), []
    while stk:
        n = stk.pop()
        stk.extend(reversed(n.kids))
        if n.tag in ("ActionInfo", "Action", "action"):
            row = {**{c.tag: (c.attrib.get("value") or c.text).strip() for c in n.kids}, **n.attrib}
            out.append(_rec_map(row, p.stem, fam, rel, (n.line, n.col, n.idx)))
    return out
def _audit_graph(db_dir: Path, snap: dict) -> None:
    act_dir, ds = db_dir / "Action", snap["diags"]
    paths = sorted(act_dir.rglob("*")) if act_dir.is_dir() else []
    for p in [x for x in paths if x.is_file() and x.suffix.lower() in (".xml", ".json", ".csv")]:
        sub = p.relative_to(db_dir).as_posix()
        rel, fam = f"{DB_REL}/{sub}", _fam(f"/Database/{sub}")
        recs = _xml_recs(p, rel, fam, ds) if p.suffix.lower() == ".xml" else [
            _rec_map(r, str(r.get("owner") or p.stem), fam, rel, (ln, 0, i))
            for i, (ln, r) in enumerate(_read_table(p, ds, (("actions", "action"),)), 1)]
        for r in [x for x in recs if x.aid]:
            key = f"{r.owner}:{r.aid}"
            if key in snap["actions"]:
                _err(ds, "DUPLICATE_ACTION_ID", "c", r.fam, r.file, (r.line, r.col, r.idx), r.aid, key)
            else:
                snap["actions"][key] = r
    for own in {r.owner for r in snap["actions"].values()}:
        _check_owner_graph({r.aid: r for r in snap["actions"].values() if r.owner == own}, ds)
def _check_owner_graph(tbl: dict[str, ActRec], ds: list) -> None:
    edges: dict[str, list] = {aid: [] for aid in tbl}
    for r in tbl.values():
        loc = (r.line, r.col, r.idx)
        if r.par and r.par not in tbl:
            _err(ds, "MISSING_PARENT_ACTION", "c", r.fam, r.file, loc, r.aid, f"No parent '{r.par}'")
        for kind, tgt in (("override", r.ovr), ("next", r.nxt)):
            if tgt and tgt not in tbl:
                _err(ds, "DANGLING_ACTION_REF", "c", r.fam, r.file, loc, r.aid, f"Bad {kind} '{tgt}'")
            if tgt and tgt in tbl:
                edges[r.aid].append((tgt, r))
        if r.pt and not (D("0") < (_dec(r.pt) or D("0")) <= D("60.0")):
            _err(ds, "ILLEGAL_TIMING_PARAM", "d", r.fam, r.file, loc, r.aid, f"PlayTime={r.pt!r}")
        if r.sd and r.sd != "NONE":
            _err(ds, "PARAMETER_DRIFT", "d", r.fam, r.file, loc, r.aid, f"SpeedDependency={r.sd!r}")
    color, seen = {aid: 0 for aid in tbl}, set()
    def visit(curr: str, path: list[str]) -> None:
        color[curr] = 1
        for nxt, s in edges[curr]:
            if color[nxt] == 1 and (curr, nxt) not in seen:
                seen.add((curr, nxt))
                _err(ds, "CYCLIC_OVERRIDE_CHAIN", "c", s.fam, s.file, (s.line, s.col, s.idx), s.aid,
                     " -> ".join(path[path.index(nxt):] + [nxt]))
            if color[nxt] == 0:
                visit(nxt, path + [nxt])
        color[curr] = 2
    for aid in tbl:
        if color[aid] == 0:
            visit(aid, [aid])
def _bound(raw: object, lo: str, hi: str, rel: str, txt: str, key: str, ds: list, lbl: str = "") -> None:
    val, name = _dec(raw), lbl or key
    if val is None or not (D(lo) <= val <= D(hi)):
        _err(ds, "ILLEGAL_TIMING_PARAM", "d", "COMBAT_FEEL", rel, (_jline(txt, key), 0, None), name, f"{raw!r}")
def _audit_feel(cfg: Path, bases: set[str], ds: list) -> None:
    specs = (("combat-feel-rules.json", "freeze", (("maxRetriggerCooldownSeconds", "0.02", "0.10"),
              ("minimumPlaySpeed", "0.03", "0.15"))), ("p6-combat-feel-rules.json", None,
              (("tailGuardSeconds", "0.06", "0.50"), ("earliestFraction", "0.55", "0.90"))),
             ("p9-combat-impact-matrix.json", None, (("minimumGapMs", "50", "500"),)))
    ld: dict[str, tuple[dict | None, str, str]] = {}
    for fn, sec, rules in specs:
        data, txt = _load_json(cfg / fn, f"config/{fn}", ds)
        ld[fn], obj = (data, txt, f"config/{fn}"), (data.get(sec, {}) if (data and sec) else data)
        for k, lo, hi in (rules if isinstance(obj, dict) else ()):
            _bound(obj.get(k), lo, hi, f"config/{fn}", txt, k, ds)
    d1, t1, r1 = ld["combat-feel-rules.json"]
    for i, pr in enumerate(d1.get("freeze", {}).get("durationCaps", []) if d1 else ()):
        t, c = (_dec(pr[0]), _dec(pr[1])) if isinstance(pr, list) and len(pr) == 2 else (None, None)
        if t is None or c is None or not (D("0.015") <= c <= D("0.080")) or c > t:
            loc = (_jline(t1, "durationCaps"), 0, i)
            _err(ds, "ILLEGAL_TIMING_PARAM", "d", "COMBAT_FEEL", r1, loc, f"cap[{i}]", str(pr))
    for i, it in enumerate(d1.get("cancel", []) if d1 else ()):
        tf, act = str(it.get("file", "")).strip(), str(it.get("action", "")).strip()
        ln, os_, ns_ = _jline(t1, act or tf), _dec(it.get("oldSeconds")), _dec(it.get("newSeconds"))
        if bases and tf and tf not in bases:
            _err(ds, "DANGLING_ACTION_REF", "c", Path(tf).stem.upper(), r1, (ln, 0, i), act or tf, tf)
        if os_ is None or ns_ is None or not (D("0") < ns_ <= os_):
            _err(ds, "ILLEGAL_TIMING_PARAM", "d", "COMBAT_FEEL", r1, (ln, 0, i), act or tf, "Bad cancel")
    d6, t6, r6 = ld["p6-combat-feel-rules.json"]
    for tier, raw in ((d6.get("cancelAdvanceByTierSeconds") or {}).items() if d6 else ()):
        _bound(raw, "0.010", "0.080", r6, t6, tier, ds, f"p6.{tier}")
    d9, t9, r9 = ld["p9-combat-impact-matrix.json"]
    for tier, row in ((d9.get("layers") or {}) if d9 else {}).items():
        if tier in ("light", "heavy", "break", "ex") and isinstance(row, dict):
            for fld, lo, hi in (("hitStopMs", "10", "80"), ("shakeMs", "1", "500"), ("flashMs", "1", "500")):
                _bound(row.get(fld), lo, hi, r9, t9, f'"{tier}"', ds, f"layers.{tier}.{fld}")
def audit_client(root: Path) -> dict:
    snap = {"res": {}, "ovr": [], "actions": {}, "bases": set(), "cmap": {}, "mt": {},
            "dblist_entries": 0, "cskills": [], "diags": []}
    db_dir, ds = root / DB_REL, snap["diags"]
    if db_dir.is_dir():
        _audit_dblist(db_dir, snap)
        for rel, ovr in ((ACT_REL, False), (OVR_REL, True)):
            if (root / rel).is_file():
                ent, ordered, mt, cm = _parse_manifest(root / rel, rel, "ActionList", P_ACT, True, ds)
                snap["mt"][rel], _ = mt, snap["cmap"].update(cm)
                snap.update({"ovr": ordered} if ovr else {"res": ent})
        snap["bases"], rlow = {Path(k).name for k in snap["res"]}, {k.lower() for k in snap["res"]}
        for rp, fam, it in [x for x in snap["ovr"] if x[0].lower() not in rlow]:
            _err(ds, "DANGLING_ACTION_REF", "c", fam, OVR_REL, (it.line, it.col, it.idx), _aname(rp, it.idx), rp)
        _audit_graph(db_dir, snap)
    _audit_feel(root / "config", snap["bases"], ds)
    data, txt = _load_json(root / "config/client-skills.json", "config/client-skills.json", ds)
    sks = data.get("skills", []) if data else ()
    snap["cskills"] = [(_jline(txt, str(s.get("id") or s.get("skill_id") or "")), s,
                        "config/client-skills.json") for s in sks]
    return snap
def _chk_hash(owners: dict, key: str, exp: int | None, fam: str, rel: str, loc: tuple, act: str, ds: list) -> int:
    comp = item_hash_32(key)
    seen = owners.setdefault(comp, set())
    if exp is not None and exp != comp:
        _err(ds, "ITEM_HASH_MISMATCH", "d", fam, rel, loc, act, f"Hash '{key}': {exp}!={comp}")
    if seen and key not in seen:
        _err(ds, "ITEM_HASH_COLLISION", "d", fam, rel, loc, act, f"Collision({comp}) {sorted(seen)}")
    seen.add(key)
    return comp
def _val_skill(sid: str, fam: str, rel: str, loc: tuple, row: dict, ds: list) -> bool:
    sp = (("AttackNum", "attack_num", 1), ("MaxLevel", "max_level", 1), ("ConsumeMp", "consume_mp", 0),
          ("AttackPowerRate", "attack_power_rate", 100),
          ("AttackPowerRatePerLevel", "power_per_level", 0), ("Cooldown", "cooldown", 0))
    hits, mlv, mp, pwr, grw, cd = vals = [_dec(row.get(a, row.get(b, d))) for a, b, d in sp]
    bad = (None in vals or mlv < 1 or not (1 <= hits <= 256) or hits != int(hits) or pwr <= 0
           or grw < 0 or mp < 0 or cd < 0 or cd >= D("9223372036.854775807"))
    if bad:
        _err(ds, "SERVER_SKILL_BOUNDS_DRIFT", "d", fam, rel, loc, sid, f"Skill '{sid}' out of bounds")
    if "pulse_ms" in row and not (D("50") <= (_dec(row.get("pulse_ms")) or D("-1")) <= D("500")):
        _err(ds, "PARAMETER_DRIFT", "d", fam, rel, loc, sid, f"pulse_ms={row.get('pulse_ms')}")
        return False
    return not bad
def _ingest_sk(e: dict, fam: str, rel: str, loc: tuple, exp: int | None, own, seen, snap) -> None:
    sid = str(e.get("skill_id") or e.get("id") or "").strip()
    if not sid or not _val_skill(sid, fam, rel, loc, e, snap["diags"]):
        return
    hv = _chk_hash(own, sid, exp, fam, rel, loc, sid, snap["diags"])
    if hv in seen and seen[hv] != (sid, e):
        _err(snap["diags"], "AMBIGUOUS_SERVER_SKILL", "d", fam, rel, loc, sid, f"Dup '{sid}'")
        snap["skills"].pop(sid, None)
    else:
        seen[hv], snap["skills"][sid] = (sid, e), (e, loc[0], rel)
def load_server_catalog(path: Path) -> dict:
    snap, owners, seen_sk = _srv(str(path), True), {}, {}
    secs = (("actions", "action"), ("skills", "skill"))
    for idx, (ln, e) in enumerate(_read_table(path, snap["diags"], secs), 1):
        fam = str(e.get("family") or e.get("owner") or e.get("owner_class") or "SERVER").strip().upper()
        exp, loc = (int(e["hash"]) if e.get("hash") not in (None, "") else None), (ln, 0, idx)
        if str(e.get("kind", "action")).strip().lower() == "skill":
            _ingest_sk(e, fam, path.name, loc, exp, owners, seen_sk, snap)
            continue
        res, own = str(e.get("resource") or e.get("path") or "").strip(), str(e.get("owner") or "").strip()
        aid = str(e.get("action_id") or e.get("action") or e.get("id") or "").strip()
        if res:
            snap["res"][res] = (res, _fam(res, fam if fam != "SERVER" else ""), ln, idx)
        if aid:
            _chk_hash(owners, f"{own}{aid}" if own else aid, exp, fam, path.name, loc, aid, snap["diags"])
            snap["actions"][f"{own}:{aid}" if own else aid] = _rec_map(e, own, fam, path.name, loc)
    return snap
def load_server_sqlite(db_path: Path) -> dict:
    snap, rel = _srv(str(db_path), True), db_path.name
    try:
        conn = sqlite3.connect(f"file:{db_path.resolve().as_posix()}?mode=ro", uri=True)
    except sqlite3.Error as exc:
        _err(snap["diags"], "SQLITE_OPEN_ERROR", "d", "SERVER", rel, (1, 0, None), rel, str(exc))
        return snap
    tbls = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    sql = "SELECT row_id, Id, src_file, ActionType, SpeedDependency, PlayTime, NextActionId FROM ActionInfo"
    for rid, aid, sf, at, sd, pt, nxt in (conn.execute(sql) if "ActionInfo" in tbls else ()):
        own, fam, r_i, s = Path(str(sf)).stem, _fam(f"/Database/{sf}"), int(rid), lambda v: str(v or "")
        r = ActRec(str(aid), own, fam, rel, r_i, 0, r_i, "", "", s(nxt), s(pt), s(sd), s(at))
        snap["actions"][f"{own}:{aid}"] = r
        if (_dec(r.pt) or D("0")) <= 0 or (r.aid == "SelfDestroy" and (r.at != "PASSIVE" or r.nxt != "")):
            _err(snap["diags"], "ILLEGAL_TIMING_PARAM", "d", fam, rel, (r_i, 0, r_i), r.aid, str(r_i))
    known = {item_hash_32(r.owner + r.aid): r for r in snap["actions"].values()}
    q = conn.execute("SELECT Hash, ClassId FROM ActionList") if "ActionList" in tbls else ()
    for i, (hv, cid) in enumerate(q, 1):
        r = known.get(int(hv))
        if r is not None and r.owner != str(cid):
            _err(snap["diags"], "ITEM_HASH_MISMATCH", "d", r.fam, rel, (i, 0, i), r.aid, f"{cid}!={r.owner}")
    conn.close()
    return snap
def load_server_tree(server_root: Path) -> dict:
    snap = _srv(str(server_root), False)
    specs = (("ActionList.xml", "ActionList", P_ACT), ("SkillList.xml", "SkillList", "/Database/Skill/"))
    for db_dir in (server_root / "Common/Database", server_root / "resource-minimal/Common/Database"):
        for fn, tag, pfx in [x for x in specs if (db_dir / x[0]).is_file()]:
            rel = (db_dir / fn).relative_to(server_root).as_posix()
            rm, _, _, _ = _parse_manifest(db_dir / fn, rel, tag, pfx, False, snap["diags"], req_type=True)
            if tag == "ActionList":
                snap["auth"], _ = True, snap["res"].update({r: (r, fam, n.line, n.idx) for r, (_, fam, n) in rm.items()})
    return snap
def _reconcile_skills(client: dict, server: dict, ds: list) -> None:
    slots: dict[tuple[str, str], str] = {}
    for ln, csk, rel in (client["cskills"] if server["skills"] else ()):
        sid = str(csk.get("id") or csk.get("skill_id") or "").strip()
        cid, slot = str(csk.get("class_id") or "").strip(), str(csk.get("slot") or "").strip()
        fam, loc = cid.upper() or "SKILL", (ln, 0, None)
        if slot and slots.setdefault((cid, slot), sid) != sid:
            _err(ds, "SKILL_SLOT_CONFLICT", "d", fam, rel, loc, sid, f"Slot ({cid},{slot})")
        if sid not in server["skills"]:
            _err(ds, "ORPHAN_CLIENT_ACTION", "c", fam, rel, loc, sid, f"Skill '{sid}' absent")
            continue
        ssk = server["skills"][sid][0]
        raw_c = (ssk.get("owner_class", ""), *ssk.get("usable_classes", []))
        allowed = {str(x).strip() for x in raw_c if str(x).strip()}
        if allowed and cid not in allowed:
            _err(ds, "SKILL_CLASS_MISMATCH", "d", fam, rel, loc, sid, f"permitsClass denied: {cid!r}")
        if _dec(csk.get("cooldown", ssk.get("cooldown", 0))) != _dec(ssk.get("cooldown", 0)):
            _err(ds, "PARAMETER_DRIFT", "d", fam, rel, loc, sid, "Cooldown drift")
        for fld, lo, hi in (("global_cooldown_ms", D("150"), D("500")), ("hit_stop_ms", D("0"), D("80"))):
            if fld in csk and not (lo <= (_dec(csk.get(fld)) or D("-1")) <= hi):
                _err(ds, "PARAMETER_DRIFT", "d", fam, rel, loc, sid, f"{fld}={csk.get(fld)}")
def cross_reference(client: dict, server: dict) -> list[dict]:
    ds = list(client["diags"]) + list(server["diags"])
    for res, (_, fam, n) in (client["res"].items() if server["res"] else ()):
        if res not in server["res"]:
            _err(ds, "ORPHAN_CLIENT_ACTION", "c", fam, ACT_REL, (n.line, n.col, n.idx), _aname(res, n.idx), res)
    for res, (_, fam, ln, idx) in server["res"].items():
        if res not in client["res"]:
            _err(ds, "ORPHAN_SERVER_ACTION", "s", fam, server["src"], (ln, 0, idx), _aname(res, idx), res)
    for k, cr in (client["actions"].items() if server["actions"] else ()):
        sr, loc = server["actions"].get(k), (cr.line, cr.col, cr.idx)
        if sr is None:
            _err(ds, "ORPHAN_CLIENT_ACTION", "c", cr.fam, cr.file, loc, cr.aid, f"Absent '{k}'")
            continue
        if (cr.pt and sr.pt and _dec(cr.pt) != _dec(sr.pt)) or (cr.nxt and sr.nxt and cr.nxt != sr.nxt):
            _err(ds, "PARAMETER_DRIFT", "d", cr.fam, cr.file, loc, cr.aid, f"{cr.pt}/{sr.pt} {cr.nxt}/{sr.nxt}")
    for k, sr in (server["actions"].items() if client["actions"] else ()):
        if k not in client["actions"]:
            _err(ds, "ORPHAN_SERVER_ACTION", "s", sr.fam, sr.file, (sr.line, sr.col, sr.idx), sr.aid, k)
    _reconcile_skills(client, server, ds)
    return ds
def run_audit(client_root: Path, server_root: Path | None = None, server_catalog: Path | None = None,
              server_sqlite: Path | None = None, *, strict: bool = False) -> dict[str, object]:
    c = audit_client(client_root)
    fn, arg = next(((f, a) for a, f in ((server_catalog, load_server_catalog), (server_sqlite, load_server_sqlite),
                    (server_root, load_server_tree)) if a), (_srv, "none"))
    sv = fn(arg)
    raw, lk = cross_reference(c, sv), lambda d: (d["file"], d["code"], d["fingerprint_key"]) in BASELINE_LOCK
    known = [dict(d, severity="baseline_known") for d in raw if not strict and lk(d)]
    blk = [d for d in raw if strict or not lk(d)]
    cats = {v: [d for d in blk if d["category"] == v] for v in CATS.values()}
    grouped: dict[str, dict[str, list[dict]]] = {}
    for d in blk:
        grouped.setdefault(d["family"], {k: [] for k in CATS.values()})[d["category"]].append(d)
    has_s = bool(sv["auth"] or sv["skills"] or sv["actions"] or sv["res"])
    st, ec = ("FAIL", 2) if blk else ("PASS", 0)
    o_c, o_s, p_d = cats["orphan_client_actions"], cats["orphan_server_actions"], cats["parameter_drift"]
    sm = {"client_action_resources": len(c["res"]), "client_override_resources": len(c["ovr"]),
          "dblist_entries": c["dblist_entries"], "player_class_mappings": len(c["cmap"]),
          "server_actions": len(sv["actions"]) + len(sv["res"]), "server_skills": len(sv["skills"]),
          "blocking_count": len(blk), "baseline_known_count": len(known),
          "orphan_client_count": len(o_c), "orphan_server_count": len(o_s), "parameter_drift_count": len(p_d)}
    return {"status": st, "exit_code": ec, "client_root": str(client_root), "server_source": sv["src"],
            "mode": "strict" if strict else "baseline-lock", "summary": sm, **cats,
            "server_reconciliation_mode": "dual_side_verified" if has_s else "client_only_server_skipped",
            "metadata": {"missing_type_resource_counts": c["mt"], "player_class_mappings": c["cmap"]},
            "grouped_by_family": grouped, "baseline_known_findings": known}
def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Unified L194 cross-repo skill & action auditor.")
    for fl in ("--server-root", "--server-catalog", "--server-sqlite", "--json-out"):
        p.add_argument(fl, type=Path, default=None)
    p.add_argument("--client-root", type=Path, default=Path("."))
    m = p.add_mutually_exclusive_group()
    m.add_argument("--baseline-lock", action="store_true")
    m.add_argument("--strict", action="store_true")
    a = p.parse_args(argv)
    rep = run_audit(a.client_root, a.server_root, a.server_catalog, a.server_sqlite, strict=a.strict)
    if a.json_out is not None:
        a.json_out.parent.mkdir(parents=True, exist_ok=True)
        a.json_out.write_text(json.dumps(rep, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    s = rep["summary"]
    print(f"[L194] {rep['status']} mode={rep['mode']} actions={s['client_action_resources']} "
          f"overrides={s['client_override_resources']} dblist={s['dblist_entries']} "
          f"classes={s['player_class_mappings']} baseline={s['baseline_known_count']}/7 blk={s['blocking_count']}")
    for fam, grps in sorted(rep["grouped_by_family"].items()):
        for d in (x for tbl in CATS.values() for x in grps[tbl]):
            ix = f" item#{d['item_index']}" if d["item_index"] is not None else ""
            print(f"  [{fam}] {d['code']} {d['file']}:{d['line']}:{d['column']}{ix} ({d['action_name']}): "
                  f"{d['message']}")
    return int(rep["exit_code"])
if __name__ == "__main__":
    sys.exit(main())
