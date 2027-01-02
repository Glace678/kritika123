#!/usr/bin/env python3
# 【模块职责】统一静态审计客户端 C++/Java 偏移、LP64 结构体隐式填充洞、6B/3B 线协议与 Opcode 碰撞。
# 【上游入口与下游输出】只读扫描客户端源码与可选服务端/opcodes.csv/客户端清单，输出统一 JSON 报告与退出码。
# 【线程模型与不变量】纯 Python 3 标准库单线程只读执行，严禁 Hook、封包注入或改动任何存量仓库文件。
# 【安全修改指南】严守 450 行/50 行/3 层嵌套门禁；修改后运行 pytest tools/client_security_lab/test_l190_packet_hook_audit.py。
from __future__ import annotations
import argparse, ast, csv, hashlib, json, operator as op_, re, shutil, subprocess, sys
from collections import defaultdict
from pathlib import Path
from typing import Any
D = dict[str, Any]
AUTH_HDR, AUTH_CRYPT, AUTH_HB, AUTH_TRL, AUTH_POLY = 6, 4, 0x0237, 3, 0x8005
AUTH_HASHES, AUTH_DUL1, AUTH_DLR1 = {0x55E0, 0x73DE, 0xFCAA}, 0x314C5544, 0x31524C44
PROTO_PREFIX = "Apple::Protocol::"
SCALAR_TYPES = {t: (sz, sz) for sz, ts in (
    (1, "bool,char,signed char,unsigned char,int8_t,uint8_t"), (2, "short,short int,signed short,unsigned short,"
        "int16_t,uint16_t"), (4, "int,signed,signed int,unsigned,unsigned int,int32_t,uint32_t,float"),
    (8, "long,long int,unsigned long,long long,unsigned long long,int64_t,uint64_t,size_t,ptrdiff_t,intptr_t,"
        "uintptr_t,double")) for t in ts.split(",")}
PADDING_BASELINE = {
    "engine_physics_next/zenith_exports.h": {
        ("KpuDuelSpan", "<tail>", 92), ("KpuMovingHull", "center", 12), ("KpuCameraPose", "fit", 68),
        ("KpuCameraFrame", "<tail>", 268), ("KpuCameraSchedule", "<tail>", 28), ("KpuHudSprite", "<tail>", 84)},
    "engine_physics_next/kpu_authored_scene_layout.h": set(), "native/p18_job_arena/arena_api.h": set(),
    "zenith/physics/arena_frame.hpp": {("Frame", "left", 44), ("Snapshot", "<tail>", 12)}}
BUILTIN_COMPACT = (
    "0002|F:PvpSystem::ChannelListResult,008D|T:QuestSystem::GiveUp,0138|T:QuestSystem::Complete,0462|F:SessionS"
    "ystem::Ping,04B2|T:QuestSystem::Accept,04CE|F:PlayerManagementSystem::CreatePlayer,066D|F:InventorySystem::I"
    "nvenItemMoveResult,07D5|F:StageSystem::CreatePlayer,0880|T:PvpSystem::RequestLeaveRoom,0A45|T:SessionSystem:"
    ":Alive,0B3F|F:PvpSystem::JoinRoomResult,0C5D|T:StageSystem::LocalPlayerDead,0C66|T:InventorySystem::Move,0C6"
    "9|F:StageSystem::CreateOtherPlayer")
_RAW_COLLISIONS = (
    "06D8|T:EventSystem::RequestPlayingAttendRoulette|T:FriendSystem::BestFriendRequestCancel,3DD6|F:FriendSystem"
    "::BreakMentorAgreeRequest|F:PartySystem::SetLeader,4498|T:CollectionSystem::UseSoulStone|T:MarketSystem::Req"
    "uestProductList,498A|F:CashShopSystem::RequestBillingFail|F:ShopSystem::SetSelectedSellItemsToFixedNpc,6E21|"
    "F:PartySystem::CreatePartyResult|F:RaidSystem::RequestStartRaid,930F|F:MarketSystem::RequestMyProductList|F:"
    "StageSystem::NotifyFailBuffIgnored,C843|T:CashExchangeSystem::RequestBuyGoldInfo|T:ItemTransformSystem::Refo"
    "rgeDice,D41F|T:FriendSystem::SearchAccount|T:RankSystem::RequestVipRankList,E727|F:InventorySystem::OpenItem"
    "PackageResult|F:RankSystem::ListWorldBossContribution,E7E5|F:EventSystem::SendEventRewardFailed|F:EventSyste"
    "m::SetEventInfoEnd,021F|F:StageSystem::LicenseSet|T:GuildSystem::ReceiveSiegeReward,4719|F:ActorSystem::DpsS"
    "tageInfosChange|T:DailyTodoSystem::RequestResetDailyTodo,584E|F:InventorySystem::ItemLockStateChangeList|T:S"
    "tageSystem::JoinTestVillage,5C9F|F:ActionSystem::RollDice|T:SessionSystem::UpdatePlayerOption,729D|F:TradeSy"
    "stem::PutGold|T:ActionSystem::SetSkillInfiniteMode,82C2|F:StageSystem::AdditionalNpcPopFailed|T:StageSystem:"
    ":GetChaosTowerRandomBuff,B1CA|F:SubMissionSystem::OnActiveSubMissionChange|T:MarketSystem::RequestBuyProduct"
    "Info,BA74|F:StageSystem::StageReward|T:GuildSystem::GetSiegeOwners")
SYSTEM_RESERVED = {0x0237: {"opcode": "0x0237", "name": "FrameCodec::OP_HEARTBEAT",
                            "stream_hash": "0x73DE", "direction": "BOTH"}}
BIN_OPS = {ast.Add: op_.add, ast.Sub: op_.sub, ast.Mult: op_.mul, ast.FloorDiv: op_.floordiv,
           ast.Div: op_.floordiv, ast.LShift: op_.lshift, ast.RShift: op_.rshift,
           ast.BitOr: op_.or_, ast.BitAnd: op_.and_}
def _expand(tag: str) -> tuple[str, str]:
    dr = "C2S" if tag.startswith("T:") else "S2C"
    return dr, PROTO_PREFIX + ("ToServer::" if dr == "C2S" else "FromServer::") + tag[2:]
KNOWN_HASH_COLLISIONS = {int(r.split("|")[0], 16): frozenset({_expand(r.split("|")[1]), _expand(r.split("|")[2])})
                         for r in _RAW_COLLISIONS.split(",")}
def _add(fs: list[D], c: str, p: str, f: str, e: int, a: int, m: str) -> None:
    fs.append({"code": c, "packet": p, "field": f, "expected_offset": e, "actual_offset": a, "detail": m})
def _pkt(name: str, dr: str, op: str, tot: int, flds: list[D]) -> D:
    return {"packet": name, "direction": dr, "opcode": op, "total_bytes": tot, "fields": flds}
def _flds(rows: tuple[tuple[str, int, int, str], ...], end: str = "little") -> list[D]:
    return [{"name": n, "offset": o, "size": s, "type": tp, "endian": end} for n, o, s, tp in rows]
def calc_opcode(fullname: str) -> int:
    acc = 0
    for ch in hashlib.md5(fullname.encode("utf-8")).hexdigest().lower():
        acc = (ord(ch) % 31 + acc * 31) % 64000000
    return acc & 0xFFFF
def parse_u16(raw: str | int) -> int:
    val = raw if isinstance(raw, int) else int(str(raw).strip(), 0)
    if not 0 <= val <= 0xFFFF:
        raise ValueError(f"Opcode out of u16 range: {raw!r}")
    return val
def _mint(text: str, pat: str, grp: int = 1, flg: int = 0) -> int:
    return int(m.group(grp), 0) if (m := re.search(pat, text, flg)) else 0
def _enums(text: str, name: str) -> list[str]:
    m = re.search(rf"enum\s+{name}\s*\{{([^}}]+)\}}", text, re.S)
    return [p.strip().split("=")[0].strip() for p in (m.group(1).split(",") if m else []) if p.strip()]
def audit_arena_frame(repo: Path, fs: list[D]) -> tuple[D, dict[str, int]]:
    t = (repo / "zenith/physics/arena_frame.hpp").read_text("utf-8")
    decl = _mint(t, r"constexpr\s+unsigned\s+frameBytes\s*=\s*(\d+)\s*;")
    cnts, flds = _enums(t, "Counter"), _enums(t, "Field")
    if not re.search(r"value\s*>>\s*\(\s*8\s*\*\s*i\s*\)", t):
        _add(fs, "ENDIAN_MISMATCH", "DUL1_ArenaFrame", "put", 0, 0, "Snapshot::put 非小端")
    wm = _mint(t, r"put\(\s*(0x[0-9a-fA-F]+)\s*,\s*(\d+)\s*\)", 2)
    wt, wu = _mint(t, r"put\(\s*frame\.tick\s*,\s*(\d+)\s*\)"), _mint(t, r"put\(\s*value\.uid\s*,\s*(\d+)\s*\)")
    wc = _mint(t, r"frame\.counts\s*\)\s*\{\s*put\([^,]+,\s*(\d+)\s*\)", 1, re.S)
    wd = _mint(t, r"bits::copy<[^>]+>\(item\)\s*,\s*(\d+)\s*\)")
    ws = _mint(t, r"value\.state\s*\)\s*\{\s*put\([^,]+,\s*(\d+)\s*\)", 1, re.S)
    ab, cb, sb = wu + 6 * wd + len(flds) * ws, len(cnts) * wc, len(flds) * ws
    ot, oc, ol, or_, tot = wm, wm + wt, wm + wt + cb, wm + wt + cb + ab, wm + wt + cb + 2 * ab
    for c, f, e, a in (("FIELD_TRUNCATION", "magic", 4, wm), ("FIELD_TRUNCATION", "tick", 8, wt),
                       ("FRAME_SIZE_MISMATCH", "frameBytes", 304, tot if decl == 304 else decl),
                       ("OFFSET_DRIFT", "left", 48, ol), ("OFFSET_DRIFT", "right", 176, or_)):
        if a != e:
            _add(fs, c, "DUL1_ArenaFrame", f, e, a, f"{f}: {e}->{a}")
    lay = _flds((("magic", 0, wm, "u32"), ("tick", ot, wt, "u64"), ("counts", oc, cb, f"i32[{len(cnts)}]")))
    for nm_, o_ in (("left", ol), ("right", or_)):
        lay += _flds(((f"{nm_}.uid", o_, wu, "u64"), (f"{nm_}.kinematics", o_ + wu, 6 * wd, "f64[6]"),
                      (f"{nm_}.state", o_ + wu + 6 * wd, sb, f"i32[{len(flds)}]")))
    ev_i = flds.index("Event") if "Event" in flds else -1
    meta = {"tick": ot, "counts": oc, "left": ol, "right": or_, "actor_event": wu + 6 * wd + ev_i * ws}
    return _pkt("DUL1_ArenaFrame", "LOCAL", f"0x{AUTH_DUL1:08X}", tot, lay), meta
def audit_duel_and_touch(repo: Path, meta: dict[str, int], fs: list[D]) -> D:
    dt = (repo / "zenith/physics/duel_packet.hpp").read_text("utf-8")
    hb, rb = _mint(dt, r"unsigned\s+header\s*=\s*(\d+);"), _mint(dt, r"unsigned\s+record\s*=\s*(\d+);")
    if hb != 32 or rb != 20 or _mint(dt, r"constexpr\s+unsigned\s+marker\s*=\s*(0x[0-9a-fA-F]+)\s*;") != AUTH_DLR1:
        _add(fs, "HEADER_LENGTH_MISMATCH", "DLR1_ClipHeader", "header", 32, hb, "DLR1 异常")
    tt = (repo / "cross_platform_runtimes/android/input/src/test/java/org/jfzr/touch/TouchDuel.java").read_text()
    ords = re.findall(r"ByteOrder\.(LITTLE_ENDIAN|BIG_ENDIAN)", tt)
    if not ords or any(item != "LITTLE_ENDIAN" for item in ords):
        _add(fs, "ENDIAN_MISMATCH", "DUL1_ArenaFrame", "ByteOrder", 0, 0, f"Java 端序: {ords}")
    od, cl = "OFFSET_DRIFT", "CROSS_LANG_OFFSET_DRIFT"
    for txt, c, f, pat, exp in (
        (dt, od, "tick", r"wide\(\s*data\s*\+\s*(\d+)\s*\)", meta["tick"]),
        (dt, od, "counts", r"load\(\s*data\s*\+\s*(\d+)\s*\+\s*i\s*\*\s*4\s*\)", meta["counts"]),
        (dt, od, "left", r"actor\(\s*data\s*\+\s*(\d+)\s*,\s*out\.left\s*\)", meta["left"]),
        (dt, od, "right", r"actor\(\s*data\s*\+\s*(\d+)\s*,\s*out\.right\s*\)", meta["right"]),
        (tt, cl, "actor.event", r"getInt\(\s*start\s*\+\s*(\d+)\s*\)", meta["actor_event"]),
        (tt, cl, "left", r"first\.acknowledge\([^,]+,\s*offset\s*\+\s*(\d+)\)", meta["left"]),
        (tt, cl, "right", r"second\.acknowledge\([^,]+,\s*offset\s*\+\s*(\d+)\)", meta["right"])):
        act = _mint(txt, pat) if re.search(pat, txt) else -1
        if act != exp:
            _add(fs, c, "DUL1_ArenaFrame", f, exp, act, f"{f} 偏移漂移")
    return _pkt("DLR1_ClipHeader", "LOCAL", f"0x{AUTH_DLR1:08X}", hb, _flds(tuple(
        (n, i * 4, 4, "u32") for i, n in enumerate("marker bytes last count base history warm checksum".split()))))
def audit_wire_contract(srv: Path | None, fs: list[D]) -> list[D]:
    hl, co, hb, hs, tl, poly = AUTH_HDR, AUTH_CRYPT, AUTH_HB, set(AUTH_HASHES), AUTH_TRL, AUTH_POLY
    if srv is not None:
        base, p = srv / "server-source/src/main/java/org/jfzr/protocol", r"\s*=\s*(0x[0-9a-fA-F]+|\d+)\s*;"
        fc, ev = (base / "FrameCodec.java").read_text(), (base / "NativeRequestEnvelope.java").read_text()
        hl, co, hb = (_mint(fc, k + p) or -1 for k in ("HEADER_LEN", "CRYPT_OFFSET", "OP_HEARTBEAT"))
        hs = {_mint(fc, k + p) for k in ("HASH_NETSTREAM", "HASH_COMPRESSED", "HASH_ADDITIONAL")}
        tl, poly = _mint(ev, r"TRAILER_BYTES\s*=\s*(\d+);") or -1, _mint(ev, r"\?\s*(0x[\da-fA-F]+)\s*:\s*0") or -1
    h_p, t_p = "FrameCodec_Header", "NativeRequestEnvelope_Trailer"
    for bad, c, pkt, f, e, a, m in (
        (hl != AUTH_HDR or co != AUTH_CRYPT, "HEADER_LENGTH_MISMATCH", h_p, "HEADER_LEN", 6, hl, f"c={co}"),
        (hs != AUTH_HASHES, "ILLEGAL_STREAM_HASH", h_p, "stream_hash", 2, 2, str(sorted(hs))),
        (hb != AUTH_HB, "SHADOW_OPCODE", h_p, "OP_HEARTBEAT", 4, 4, f"0x{hb:04X}"),
        (tl != AUTH_TRL or poly != AUTH_POLY, "TRAILER_LENGTH_MISMATCH", t_p, "crc16_0x8005", 3, tl, hex(poly))):
        if bad:
            _add(fs, c, pkt, f, e, a, m)
    hf = _flds((("total_length", 0, 2, "u16"), ("stream_hash", 2, 2, "u16"), ("opcode", 4, 2, "u16")))
    tf = _flds((("seq", 0, 1, "u8"),), "none") + _flds((("crc16_0x8005", 1, 2, "u16"),), "big")
    return [_pkt(h_p, "BIDIR", f"0x{hb:04X}", hl, hf), _pkt(t_p, "C2S", "0x0000", tl, tf)]
def eval_int_expr(expr: str | ast.AST, cs: dict[str, int]) -> int | None:
    if isinstance(expr, str):
        try:
            expr = ast.parse(expr.strip(), mode="eval").body
        except SyntaxError:
            return None
    if isinstance(expr, ast.Constant) and isinstance(expr.value, int):
        return int(expr.value)
    if isinstance(expr, ast.Name):
        return cs.get(expr.id)
    if isinstance(expr, ast.UnaryOp) and isinstance(expr.op, (ast.UAdd, ast.USub)):
        v = eval_int_expr(expr.operand, cs)
        if v is not None:
            return v if isinstance(expr.op, ast.UAdd) else -v
    if isinstance(expr, ast.BinOp) and type(expr.op) in BIN_OPS:
        l, r = eval_int_expr(expr.left, cs), eval_int_expr(expr.right, cs)
        return BIN_OPS[type(expr.op)](l, r) if l is not None and r is not None else None
    return None
def resolve_type_layout(raw: str, cs: dict[str, int], kn: dict[str, tuple[int, int]]) -> tuple[int, int] | None:
    c = re.sub(r"\s+", " ", re.sub(r"\b(?:const|volatile|struct|typename)\b", "", raw).strip())
    if c.endswith("*"):
        return (8, 8)
    if arr := re.match(r"^(?:std::)?array\s*<\s*([^,>]+)\s*,\s*([^>]+)\s*>$", c):
        el, cnt = resolve_type_layout(arr.group(1), cs, kn), eval_int_expr(arr.group(2), cs)
        return (el[0] * cnt, el[1]) if el and cnt and cnt > 0 else None
    return SCALAR_TYPES.get(c.removeprefix("std::").split("::")[-1]) or kn.get(c.split("::")[-1])
def _pack_step(arg: str, cur: int | None, stk: list[int | None]) -> int | None:
    toks = [t.strip() for t in arg.split(",") if t.strip()]
    if not toks:
        return None
    cmd = toks[0].lower()
    if cmd == "push":
        stk.append(cur)
        return int(toks[-1]) if len(toks) >= 2 and toks[-1].isdigit() else cur
    if cmd == "pop":
        return stk.pop() if stk else None
    return int(cmd) if cmd.isdigit() else cur
def _extract_consts_and_pack(cleaned: str) -> tuple[dict[str, int], dict[int, int | None]]:
    cs: dict[str, int] = {}
    ce = r"\bconstexpr\s+(?:unsigned\s+|signed\s+)?(?:int|unsigned|size_t|u?int\d+_t)\s+(\w+)\s*=\s*([^;]+);"
    for m in re.finditer(ce, cleaned):
        if (v := eval_int_expr(m.group(2), cs)) is not None:
            cs[m.group(1)] = v
    for m in re.finditer(r"\benum\s*(?:class\s+)?(?:\w+\s*)?\{([^}]*)\}", cleaned):
        nxt = 0
        for ent in [r.strip() for r in m.group(1).split(",") if r.strip()]:
            k, sep, rhs = ent.partition("=")
            nxt = p if sep and (p := eval_int_expr(rhs, cs)) is not None else nxt
            cs[k.strip()], nxt = nxt, nxt + 1
    pm, cur, stk = {}, None, []
    for lno, line in enumerate(cleaned.splitlines(), 1):
        m = re.match(r"^\s*#\s*pragma\s+pack\s*\(([^)]*)\)", line)
        pm[lno] = cur = _pack_step(m.group(1), cur, stk) if m else cur
    return cs, pm
def _parse_fields(body: str, b_ln: int) -> list[tuple[str, str, list[str], int]]:
    flat = body
    while "{" in flat:
        flat = re.sub(r"(\)\s*(?:const\s*)?)\{[^{}]*\}",
                      lambda m: m.group(1) + "\n" * m.group(0).count("\n") + ";", flat)
        flat = re.sub(r"\{[^{}]*\}", lambda m: "\n" * m.group(0).count("\n"), flat)
    res, skip = [], ("#", "static_assert", "using ", "typedef ", "enum ")
    for ms in re.finditer(r"[^;]+", flat):
        raw_s = ms.group(0)
        c = re.sub(r"^\s*(?:public|private|protected)\s*:\s*", "", raw_s).strip()
        if not c or c.startswith(skip) or ("(" in c and "(*" not in c):
            continue
        lno = b_ln + flat[: ms.start() + len(raw_s) - len(raw_s.lstrip())].count("\n")
        parts = [c] if "(*" in c else re.split(r",(?![^<>]*>)", c)
        first = parts[0].split("=", 1)[0].strip()
        fp = re.match(r"^(.+?)\(\s*\*\s*(\w+)\s*\)\s*\([^)]*\)$", first)
        m = None if fp else re.match(r"^(.+?)(\*?)\s*([A-Za-z_]\w*(?:\s*\[[^\]]+\])*)$", first)
        if not fp and not m:
            continue
        base = (fp.group(1) if fp else m.group(1)).rstrip("*").strip()
        ptr = bool(fp or m.group(2) or m.group(1).strip().endswith("*"))
        first_d = fp.group(2) if fp else m.group(3)
        for idx, ex in enumerate(parts):
            d = first_d if idx == 0 else ex.split("=", 1)[0].strip()
            nm = re.sub(r"\s*\[[^\]]+\]", "", d.lstrip("*").strip()).strip()
            if re.match(r"^[A-Za-z_]\w*$", nm):
                is_p = ptr if idx == 0 else d.startswith("*")
                res.append((nm, base + (" *" if is_p else ""), re.findall(r"\[\s*([^\]]+)\s*\]", d), lno))
    return res
def _hl(nm: str, k: str, f: str, off: int, bs: int, ln: int) -> D:
    return {"struct": nm, "kind": k, "field": f, "offset": off, "bytes": bs, "line": ln}
def layout_struct(nm: str, lno: int, body: str, b_ln: int, pack: int | None,
                  cs: dict[str, int], kn: dict[str, tuple[int, int]]) -> D:
    flds, holes, unp, ec, pc, em = [], [], [], 0, 0, 1
    for fn, ft, dims, fl in _parse_fields(body, b_ln):
        base, cnt = resolve_type_layout(ft, cs, kn), 1
        for d in dims:
            v = eval_int_expr(d, cs)
            cnt = 0 if v is None or v <= 0 else cnt * v
        if base is None or cnt <= 0:
            unp.append({"struct": nm, "field": fn, "type": ft, "dims": dims,
                        "line": fl, "reason": "unparsed_type"})
            continue
        fsz, nal = base[0] * cnt, base[1]
        eal = min(nal, pack) if pack else nal
        eoff = (ec + eal - 1) // eal * eal
        if eoff > ec:
            holes.append(_hl(nm, "internal", fn, ec, eoff - ec, fl))
        flds.append({"name": fn, "type": ft, "dims": dims, "line": fl, "size": fsz, "align": nal,
                     "effective_offset": eoff, "packed_offset": pc, "padding_before": eoff - ec})
        ec, pc, em = eoff + fsz, pc + fsz, max(em, eal)
    esz = (ec + em - 1) // em * em if ec else 0
    if esz > ec:
        holes.append(_hl(nm, "tail", "<tail>", ec, esz - ec, lno))
    return {"name": nm, "line": lno, "pack_alignment": pack, "effective_size": esz, "effective_align": em,
            "packed_size": pc, "tail_padding": esz - ec, "fields": flds,
            "padding_holes": holes, "unparsed_types": unp}
def audit_source(text: str, label: str = "<memory>") -> D:
    cleaned = re.sub(r"//[^\r\n]*", "", re.sub(r"/\*[\s\S]*?\*/", lambda m: "\n" * m.group(0).count("\n"), text))
    cs, pm = _extract_consts_and_pack(cleaned)
    kn: dict[str, tuple[int, int]] = {}
    for m in re.finditer(r"\busing\s+(\w+)\s*=\s*std::array\s*<\s*([^,>]+)\s*,\s*([^>]+)\s*>\s*;", cleaned):
        el, cnt = resolve_type_layout(m.group(2).strip(), cs, kn), eval_int_expr(m.group(3), cs)
        if el and cnt and cnt > 0:
            kn[m.group(1)] = (el[0] * cnt, el[1])
    structs, holes, unp, pos, divs = [], [], [], 0, []
    while m := re.search(r"\b(typedef\s+)?struct\s*(?:(\w+)\s*)?\{", cleaned[pos:]):
        ob, dep, cb = pos + m.end() - 1, 0, len(cleaned) - 1
        for idx in range(ob, len(cleaned)):
            dep += {"{": 1, "}": -1}.get(cleaned[idx], 0)
            if dep == 0:
                cb = idx
                break
        tail = cleaned[cb + 1 : cb + 96]
        alias = tail[: tail.find(";")].strip() if ";" in tail else ""
        nm = alias.split(",")[0].strip() if m.group(1) and alias else (m.group(2) or "")
        if nm and re.match(r"^[A-Za-z_]\w*$", nm):
            lno, bln = cleaned[: pos + m.start()].count("\n") + 1, cleaned[: ob + 1].count("\n") + 1
            info = layout_struct(nm, lno, cleaned[ob + 1 : cb], bln, pm.get(lno), cs, kn)
            kn[nm] = (info["effective_size"], info["effective_align"])
            structs.append(info)
            holes.extend(info["padding_holes"])
            unp.extend(info["unparsed_types"])
            if cs.get("frameBytes") == 304 and nm == "Frame":
                df = [{"field": f["name"], "memory_offset": f["effective_offset"],
                       "packed_offset": f["packed_offset"], "wire_offset": f["packed_offset"] + 4,
                       "delta_from_packed": f["effective_offset"] - f["packed_offset"]}
                      for f in info["fields"] if f["effective_offset"] != f["packed_offset"]]
                divs.append({"struct": "zenith::duel::Frame", "wire_protocol": "DUL1", "wire_bytes": 304,
                             "memory_size": info["effective_size"], "packed_payload_size": info["packed_size"],
                             "magic_header_bytes": 4, "field_offset_diffs": df})
        pos = cb + 1
    return {"file": label, "structs": structs, "padding_holes": holes,
            "unparsed_types": unp, "wire_divergences": divs}
def verify_with_gpp(path: Path, repo: Path, holes: list[D]) -> D:
    if not (gpp := shutil.which("g++")):
        return {"available": False, "matched": False, "reason": "g++ not found"}
    inc = '"engine_physics_next/zenith_bridge.h"' if path.name == "zenith_exports.h" else f'"{path.as_posix()}"'
    cmd = [gpp, "-std=c++20", "-Wpadded", "-fsyntax-only", "-x", "c++", "-I", str(repo),
           "-I", str(repo / "engine_physics_next"), "-I", str(repo / "zenith/physics"), "-"]
    src = f"#include <stdint.h>\n#include <stddef.h>\n#include <array>\n#include {inc}\n"
    proc = subprocess.run(cmd, input=src, text=True, capture_output=True, check=False)
    pat = r"^(.+?):(\d+):\d+:\s*warning:\s*(.+?)\s*\[-Wpadded\]"
    warns = [{"file": m.group(1), "line": int(m.group(2)), "message": m.group(3)}
             for ln in proc.stderr.splitlines() if (m := re.match(pat, ln)) and Path(m.group(1)).name == path.name]
    ok = proc.returncode == 0 and sorted(w["line"] for w in warns) == sorted(int(h["line"]) for h in holes)
    return {"available": True, "returncode": proc.returncode, "gpp_warning_count": len(warns),
            "static_hole_count": len(holes), "matched": ok, "warnings": warns}
def audit_padding(repo: Path, wire: bool, use_gpp: bool, fs: list[D]) -> tuple[D, D | None]:
    frep, new_h, span = [], 0, None
    for rel, allowed in PADDING_BASELINE.items():
        if not (tgt := repo / rel).is_file():
            continue
        rep = audit_source(tgt.read_text(encoding="utf-8", errors="replace"), label=rel)
        if use_gpp:
            rep["gpp_verification"] = gv = verify_with_gpp(tgt, repo, rep["padding_holes"])
            if not gv["matched"]:
                _add(fs, "GPP_PADDING_MISMATCH", rel, "g++", 0, 0, "g++ -Wpadded 不一致")
        for h in rep["padding_holes"]:
            if wire or (h["struct"], h["field"], h["offset"]) not in allowed or h["bytes"] != 4:
                new_h += 1
                _add(fs, "STRUCT_PADDING_DRIFT", h["struct"], h["field"],
                     h["offset"], h["offset"] + h["bytes"], f"{rel}: {h['bytes']}B {h['kind']}")
        for u in rep["unparsed_types"]:
            _add(fs, "UNPARSED_TYPE", u["struct"], u["field"], u["line"], u["line"], u["type"])
        if rel == "engine_physics_next/zenith_exports.h":
            if st := next((s for s in rep["structs"] if s["name"] == "KpuDuelSpan"), None):
                rows = tuple((f["name"], f["effective_offset"], f["size"],
                              f"{f['type']}[{f['dims'][0]}]" if f["dims"] else f["type"]) for f in st["fields"])
                span = _pkt("KpuDuelSpan", "ABI", "0x0000", st["effective_size"], _flds(rows))
        frep.append(rep)
    tot, unp = sum(len(r["padding_holes"]) for r in frep), sum(len(r["unparsed_types"]) for r in frep)
    return {"wire_protocol": wire, "files": frep, "total_holes": tot,
            "new_holes": new_h, "unparsed_count": unp}, span
def _op_err(fs: list[D], vs: list[D], c: str, nm: str, f: str, op: int, m: str, **kw: Any) -> None:
    _add(fs, c, nm, f, 4, 4, m)
    vs.append({"code": c, "packet_name": nm, "observed_opcode": f"0x{op:04X}", **kw})
def detect_prefix_omission(name: str, obs: int) -> tuple[bool, str | None, int | None]:
    if name.startswith(PROTO_PREFIX):
        ok = calc_opcode(name[len(PROTO_PREFIX) :]) == obs
        return (True, name, calc_opcode(name)) if ok else (False, None, None)
    canon = PROTO_PREFIX + name
    return calc_opcode(name) == obs, canon, calc_opcode(canon)
def load_opcodes(csv_arg: str) -> tuple[list[tuple[int, str, str, str]], str]:
    if not csv_arg or csv_arg == "builtin":
        return [(int(x.split("|")[0], 16), _expand(x.split("|")[1])[1], _expand(x.split("|")[1])[0],
                 "formula-verified") for x in BUILTIN_COMPACT.split(",")], "builtin"
    rows = []
    for raw in Path(csv_arg).read_text("utf-8").splitlines():
        if (line := raw.strip()) and not line.startswith("#"):
            c = [x.strip() for x in next(csv.reader([line]))]
            if len(c) >= 3:
                rows.append((parse_u16(c[0]), c[1], c[2].upper(), c[3] if len(c) > 3 else "formula-verified"))
    return rows, str(csv_arg)
def _chk_row(op: int, nm: str, dr: str, st: str, fs: list[D], vs: list[D]) -> int:
    is_to, is_fr = bool(re.search(r"(?:^|::)ToServer::", nm)), bool(re.search(r"(?:^|::)FromServer::", nm))
    omit, canon, cop = detect_prefix_omission(nm, op)
    if (not nm.startswith(PROTO_PREFIX) and not omit) or (not is_to and not is_fr) or st != "formula-verified":
        _op_err(fs, vs, "SHADOW_OPCODE", nm, "opcode", op, f"status={st}")
        return 0
    ed = "C2S" if is_to else "S2C"
    if dr not in ("C2S", "S2C") or dr != ed:
        _op_err(fs, vs, "DIRECTION_REVERSED", nm, "direction", op, f"{ed}!={dr}")
    eop = cop if omit and cop is not None else calc_opcode(nm)
    if op != eop or omit:
        _op_err(fs, vs, "HASH_FORMULA_MISMATCH", nm, "opcode", op, f"0x{eop:04X}!=0x{op:04X}",
                expected_opcode=f"0x{eop:04X}", prefix_omission_detected=omit, canonical_name=canon)
        return 1
    return 0
def _chk_cpkts(cpkts: list[D], by_nm: dict[str, tuple[int, str, str]],
               by_op: dict[int, list[tuple[str, str]]], fs: list[D], vs: list[D]) -> None:
    for p in cpkts:
        nm, dr, op = str(p["name"]).strip(), str(p["direction"]).strip().upper(), parse_u16(p["opcode"])
        if op in SYSTEM_RESERVED:
            continue
        auth = by_nm.get(nm) or (None if nm.startswith(PROTO_PREFIX) else by_nm.get(PROTO_PREFIX + nm))
        if not auth:
            code = "DUPLICATE_OPCODE" if op in by_op else "SHADOW_OPCODE"
            _op_err(fs, vs, code, nm, "opcode", op, f"0x{op:04X}")
            continue
        aop, anm, adr = auth
        if dr != adr:
            _op_err(fs, vs, "DIRECTION_REVERSED", nm, "direction", op, f"{adr}!={dr}",
                    expected_opcode=f"0x{aop:04X}")
        if op != aop or nm != anm:
            omit, canon, _ = detect_prefix_omission(nm, op)
            _op_err(fs, vs, "HASH_FORMULA_MISMATCH", nm, "opcode", op, f"0x{aop:04X}!=0x{op:04X}",
                    expected_opcode=f"0x{aop:04X}", prefix_omission_detected=omit, canonical_name=canon or anm)
def audit_opcodes(csv_arg: str, obs_list: list[int], cpkts: list[D] | None, fs: list[D]) -> D:
    rows, src = load_opcodes(csv_arg)
    by_do, by_op, by_nm, vs, grps, bad = defaultdict(list), defaultdict(list), {}, [], [], 0
    for op, nm, dr, st in rows:
        by_do[(dr, op)].append(nm)
        by_op[op].append((dr, nm))
        by_nm.setdefault(nm, (op, nm, dr))
        bad += _chk_row(op, nm, dr, st, fs, vs)
    for op, grp in sorted(by_op.items()):
        if len(grp) <= 1:
            continue
        ps, ap = set(grp), KNOWN_HASH_COLLISIONS.get(op)
        if ap and len(ps) == len(grp) and ps.issubset(ap) and all(calc_opcode(n) == op for _, n in grp):
            k = "same_direction" if len({d for d, _ in grp}) == 1 else "cross_direction"
            grps.append({"opcode": f"0x{op:04X}", "kind": k,
                         "entries": [{"direction": d, "name": n} for d, n in grp]})
            continue
        _op_err(fs, vs, "DUPLICATE_OPCODE", grp[-1][1], "opcode", op, f"0x{op:04X}")
    for obs in obs_list:
        if obs not in by_op and obs not in SYSTEM_RESERVED:
            _op_err(fs, vs, "SHADOW_OPCODE", f"Unregistered_0x{obs:04X}", "opcode", obs, f"0x{obs:04X}")
    _chk_cpkts(cpkts or [], by_nm, by_op, fs, vs)
    sc = sum(1 for g in grps if g["kind"] == "same_direction")
    khc = {"total_groups": len(grps), "same_direction_count": sc,
           "cross_direction_count": len(grps) - sc, "groups": grps}
    return {"source": src, "total_entries": len(rows), "distinct_opcodes": len(by_op),
            "distinct_directed_opcodes": len(by_do), "formula_mismatch_count": bad, "known_hash_collisions": khc,
            "system_reserved_frames": list(SYSTEM_RESERVED.values()),
            "client_packets_checked": len(cpkts) if cpkts else 0, "violations_count": len(vs), "violations": vs}
def run_audit(repo_root: Path, opcodes_csv: str = "builtin", server_root: Path | None = None,
              client_packets: list[D] | None = None, observed_opcodes: list[int] | None = None,
              wire_protocol: bool = False, verify_gpp: bool = False) -> D:
    fs: list[D] = []
    arena_spec, meta = audit_arena_frame(repo_root, fs)
    dlr_spec = audit_duel_and_touch(repo_root, meta, fs)
    pad_rep, span_spec = audit_padding(repo_root, wire_protocol, verify_gpp, fs)
    pkts = [arena_spec, dlr_spec] + ([span_spec] if span_spec else []) + audit_wire_contract(server_root, fs)
    op_rep = audit_opcodes(opcodes_csv, observed_opcodes or [], client_packets, fs)
    summary = {"packets_audited": len(pkts), "opcodes_audited": op_rep["total_entries"], "finding_count": len(fs),
               "padding_files_audited": len(pad_rep["files"]), "padding_holes_total": pad_rep["total_holes"],
               "opcode_source": op_rep["source"]}
    return {"passed": not fs, "summary": summary, "packets": pkts,
            "padding_audit": pad_rep, "opcode_audit": op_rep, "findings": fs}
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="JFZR 洁净室双向协议偏移、填充洞与 Opcode 统一审计器 (L190)")
    ap.add_argument("--repo-root", type=Path, default=Path(__file__).resolve().parents[2])
    ap.add_argument("--opcodes-csv", default="builtin")
    ap.add_argument("--observed-opcodes", default="")
    for f in ("--server-root", "--client-packets", "--json-out"):
        ap.add_argument(f, type=Path)
    for f in ("--wire-protocol", "--verify-with-gpp"):
        ap.add_argument(f, action="store_true")
    a = ap.parse_args(argv)
    obs = [parse_u16(t) for t in a.observed_opcodes.split(",") if t.strip()]
    cpkts = json.loads(a.client_packets.read_text("utf-8")) if a.client_packets else None
    rep = run_audit(a.repo_root.resolve(), a.opcodes_csv, a.server_root,
                    cpkts, obs, a.wire_protocol, a.verify_with_gpp)
    enc = json.dumps(rep, ensure_ascii=False, indent=2)
    if a.json_out:
        a.json_out.parent.mkdir(parents=True, exist_ok=True)
        a.json_out.write_text(enc + "\n", encoding="utf-8")
    print(enc)
    return 0 if rep["passed"] else 1
if __name__ == "__main__":
    sys.exit(main())
