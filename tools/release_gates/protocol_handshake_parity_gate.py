# 【模块职责】实现握手至 0x1DD9 进城快照全链路零残余字节黄金帧核验门禁。
# 【上游入口与下游输出】离线 CLI 或单测调用；输出 JSON 报告并以退出码表征放行结论。
# 【线程模型与不变量】纯标准库无状态编解码，严格执行 cursor == len(body) 与 LZMA 安全边界。
# 【安全修改指南】严禁改动原版 Opcode、streamHash 或字段顺序，改后跑 L196 回归与 readability_lint。
"""Offline golden-frame parity gate from WhoAreYou (0x945D) to enter-town snapshot (0x1DD9)."""

from __future__ import annotations

import argparse, hashlib, json, lzma, math, struct, sys
from base64 import b64decode, b64encode
from lzma import FILTER_LZMA1, FORMAT_RAW
from pathlib import Path
from typing import Any, Callable

OP_WHO_ARE_YOU, OP_LOG_ON, OP_ACCOUNT_OPTION, OP_CHANNEL_LIST = 0x945D, 0x57B6, 0x0867, 0x7E0B
OP_ALLOW_SWITCH_CHANNEL, OP_ROLE_STATIC, OP_SCENE_PLAYER = 0x706C, 0x3B88, 0x1DD9
STREAM_NETSTREAM, STREAM_COMPRESSED, STREAM_ADDITIONAL = 0x55E0, 0x73DE, 0xFCAA
KNOWN_STREAM_HASHES = (STREAM_NETSTREAM, STREAM_COMPRESSED, STREAM_ADDITIONAL)
WHO_ARE_YOU_GST1_HEX = "01000000f8f2f2f8f8f2f2f8f2f8d97698983fbf36444600"
WHO_ARE_YOU_GST2_HEX = "02000000f8f2f2f8f8f2f2f8f2f8d97698983fbf36444600"
WHO_ARE_YOU_ENC_KEY, WHO_ARE_YOU_SERVER_TIME, WHO_ARE_YOU_TIME_TAG, WHO_ARE_YOU_TAIL = (
    0xF8F2F2F8, 4915326323185448665, 0xF8F2, 0x0046)
TYPE_ARRAY, TYPE_ASSOC_ARRAY, TYPE_DATETIME, TYPE_COMP_CFG = 14652, 52878, 30425, 39913
LZMA_MAX_BYTES, LZMA_MAX_DECOMPRESS_BYTES, LZMA_MAX_DICTIONARY_BYTES = 67108864, 4194304, 4194304
LZMA_MAX_EXPANSION_RATIO, LZMA_MIN_RATIO_CHECK_BYTES, LZMA_CHUNK_BYTES = 64, 4096, 8192
PRIM_FMT = {"u8": ("<B", 1), "i8": ("<b", 1), "u16": ("<H", 2), "i16": ("<h", 2), "bool8": ("<B", 1),
            "u32": ("<I", 4), "i32": ("<i", 4), "u64": ("<Q", 8), "i64": ("<q", 8), "f32": ("<f", 4)}
STATUS_CONTAINERS = {"String": "StringContainer", "Int": "IntContainer", "Bool": "BoolContainer",
                     "Float": "FloatContainer", "Vector": "VectorContainer", "Int64": "Int64Container"}
ATTEND_F = "AttendTime:date AttendCount:u32 ContinueAttendCount:u32"
OPT_SPEC = "AccountId:u64 Envelope:narrow Enabled:bool8 Index:u32"


class ProtocolParityError(ValueError):
    """Raised when a wire frame violates byte layout, termination, or safety bounds."""


def hash16(text: str) -> int:
    val = 0
    for ch in text:
        val = ((ord(ch) % 31) + val * 31) % 64000000
    return val & 0xFFFF


def opcode_of(name: str) -> int:
    return hash16(hashlib.md5(name.encode("utf-8")).hexdigest())


def assemble_frame(stream_hash: int, opcode: int, body: bytes) -> bytes:
    total_len = len(body) + 6
    if stream_hash not in KNOWN_STREAM_HASHES or not (6 <= total_len <= 65535):
        raise ProtocolParityError(f"Invalid frame header: stream=0x{stream_hash:04X}, len={total_len}")
    return struct.pack("<HHH", total_len, stream_hash, opcode) + body


def parse_frame(frame: bytes, expected_stream: int, expected_opcode: int) -> tuple[int, int, bytes]:
    if len(frame) < 6:
        raise ProtocolParityError(f"Truncated frame header: {len(frame)} bytes")
    total_len, stream_hash, opcode = struct.unpack_from("<HHH", frame, 0)
    if (stream_hash not in KNOWN_STREAM_HASHES or stream_hash != expected_stream
            or opcode != expected_opcode or total_len != len(frame)):
        raise ProtocolParityError(f"Frame mismatch: stream=0x{stream_hash:04X} op=0x{opcode:04X}")
    return total_len, stream_hash, frame[6:]


class LzmaProperties:
    def __init__(self, lc: int, lp: int, pb: int, dict_size: int) -> None:
        if not (lc >= 0 and lp >= 0 and (lc + lp) <= 4 and 0 <= pb <= 4
                and 4096 <= dict_size <= LZMA_MAX_DICTIONARY_BYTES):
            raise ProtocolParityError(f"Unsupported LZMA properties: {(lc, lp, pb, dict_size)}")
        self.lc, self.lp, self.pb, self.dict_size = lc, lp, pb, dict_size

    def encode(self) -> bytes:
        return struct.pack("<BI", (self.pb * 5 + self.lp) * 9 + self.lc, self.dict_size)

    @classmethod
    def decode(cls, raw: bytes) -> LzmaProperties:
        if len(raw) != 5:
            raise ProtocolParityError("LZMA properties require five bytes")
        prop, dsz = struct.unpack("<BI", raw)
        if prop >= 225 or dsz > LZMA_MAX_DICTIONARY_BYTES:
            raise ProtocolParityError("Invalid LZMA property block")
        return cls(prop % 9, (prop // 9) % 5, prop // 45, dsz)

    def filters(self) -> list[dict[str, int]]:
        return [{"id": FILTER_LZMA1, "lc": self.lc, "lp": self.lp, "pb": self.pb, "dict_size": self.dict_size}]


OPTION_LZMA = LzmaProperties(3, 0, 2, 16384)


def raw_lzma_compress(payload: bytes, props: LzmaProperties) -> bytes:
    if len(payload) > LZMA_MAX_BYTES:
        raise ProtocolParityError("Invalid raw LZMA input size")
    return lzma.compress(payload, format=FORMAT_RAW, filters=props.filters())


def _drain_lzma(payload: bytes, props: LzmaProperties, max_out: int, max_ratio: int) -> bytes:
    dec = lzma.LZMADecompressor(format=FORMAT_RAW, filters=props.filters())
    out, max_exp, chunk = bytearray(), len(payload) * max_ratio, b""
    while True:
        chunk = dec.decompress(payload if not out and not chunk else b"", max_length=LZMA_CHUNK_BYTES)
        if chunk and len(chunk) > max_out - len(out):
            raise ProtocolParityError("LZMA output exceeds allowed size")
        out.extend(chunk)
        if len(out) > LZMA_MIN_RATIO_CHECK_BYTES and len(out) > max_exp:
            raise ProtocolParityError("LZMA expansion ratio exceeds allowed limit")
        if dec.eof:
            break
        if dec.needs_input:
            raise ProtocolParityError("Truncated raw LZMA stream")
    if dec.unused_data:
        raise ProtocolParityError("Unread compressed suffix")
    return bytes(out)


def raw_lzma_decompress(payload: bytes, props: LzmaProperties, max_output: int = LZMA_MAX_DECOMPRESS_BYTES,
                        max_ratio: int = LZMA_MAX_EXPANSION_RATIO, expected_bytes: int | None = None) -> bytes:
    limit = max_output if expected_bytes is None else expected_bytes
    if (not payload or len(payload) > LZMA_MAX_BYTES or not (0 <= limit <= max_output)
            or limit > LZMA_MAX_DECOMPRESS_BYTES or max_ratio <= 0):
        raise ProtocolParityError("Invalid LZMA limits")
    if expected_bytes is not None and expected_bytes > max(LZMA_MIN_RATIO_CHECK_BYTES, len(payload) * max_ratio):
        raise ProtocolParityError("LZMA expansion ratio exceeds allowed limit")
    try:
        out = _drain_lzma(payload, props, limit, max_ratio)
    except lzma.LZMAError as exc:
        raise ProtocolParityError(f"Cannot decode LZMA stream: {exc}") from exc
    if expected_bytes is not None and len(out) != expected_bytes:
        raise ProtocolParityError("LZMA stream size differs from expected raw size")
    return out


class Wire:
    """Strict bidirectional wire codec enforcing NativeWireCodec cursor bounds."""

    def __init__(self, body: bytes | None = None, values: dict[str, Any] | None = None) -> None:
        self.reading = body is not None
        self.body, self.out, self.pos = (b"" if body is None else body), bytearray(), 0
        self.values: dict[str, Any] = {} if self.reading else (values or {})

    def raw_bytes(self, size: int, data: bytes = b"") -> bytes:
        if not self.reading:
            self.out.extend(data)
            return data
        if size < 0 or self.pos + size > len(self.body):
            raise ProtocolParityError(f"Premature EOF at byte {self.pos}, needed {size}")
        chunk, self.pos = self.body[self.pos : self.pos + size], self.pos + size
        return chunk

    def prim(self, key: str, kind: str) -> Any:
        fmt, size = PRIM_FMT[kind]
        if self.reading:
            raw_val = struct.unpack(fmt, self.raw_bytes(size))[0]
            if kind == "bool8" and raw_val not in (0, 1):
                raise ProtocolParityError(f"Invalid bool8 {key}: {raw_val}")
            val = self.values[key] = bool(raw_val) if kind == "bool8" else raw_val
        else:
            val = int(bool(self.values[key])) if kind == "bool8" else self.values[key]
            self.raw_bytes(size, struct.pack(fmt, val))
        if kind == "f32" and not math.isfinite(float(val)):
            raise ProtocolParityError(f"Nonfinite float for {key}")
        return val

    def constant_u16(self, label: str, expected: int) -> None:
        if not self.reading:
            self.raw_bytes(2, struct.pack("<H", expected))
        elif struct.unpack("<H", self.raw_bytes(2))[0] != expected:
            raise ProtocolParityError(f"Wrong {label}: expected 0x{expected:04X}")

    def header(self, field_name: str, type_tag: int) -> None:
        self.constant_u16(f"{field_name}.$fieldTag", hash16(field_name))
        self.constant_u16(f"{field_name}.$typeTag", type_tag)

    def _string(self, key: str, enc: str, ubytes: int) -> str:
        nul = b"\x00" * ubytes
        if not self.reading:
            text, raw = str(self.values[key]), str(self.values[key]).encode(enc)
            units = (len(raw) // ubytes) + 1
            if units > 65535 or "\x00" in text:
                raise ProtocolParityError(f"Invalid {enc} string for {key}")
            self.raw_bytes(2 + len(raw) + ubytes, struct.pack("<H", units) + raw + nul)
            return text
        count = struct.unpack("<H", self.raw_bytes(2))[0]
        raw = self.raw_bytes(count * ubytes)
        if count == 0 or raw[-ubytes:] != nul:
            raise ProtocolParityError(f"Unterminated {enc} string for {key}")
        try:
            text = raw[:-ubytes].decode(enc)
        except UnicodeDecodeError as exc:
            raise ProtocolParityError(f"Invalid {enc} string for {key}") from exc
        if "\x00" in text:
            raise ProtocolParityError(f"Embedded NUL in {enc} string for {key}")
        self.values[key] = text
        return text

    def fields(self, spec_str: str) -> None:
        for token in spec_str.split():
            name, kind = token.split(":")
            self.prim(name, kind) if kind in PRIM_FMT else _SIMPLE_OPS[kind](self, name)

    def obj(self, key: str, field_name: str | None, type_name: str | None, fn: Callable[[Wire], None]) -> None:
        if field_name is not None and type_name is not None:
            self.header(field_name, hash16(type_name))
        saved, self.values = self.values, (self.values.setdefault(key, {}) if self.reading else self.values[key])
        fn(self)
        self.values = saved

    def list_of(self, key: str, fn: Callable[[Wire, int], None] | None = None,
                tag: int = TYPE_ARRAY, field: str | None = None) -> None:
        self.header(key if field is None else field, tag)
        if self.reading:
            count, items = struct.unpack("<I", self.raw_bytes(4))[0], self.values.setdefault(key, [])
        else:
            items, count = self.values[key], len(self.values[key])
            self.raw_bytes(4, struct.pack("<I", count))
        if count > 65535 or (fn is None and count > 0):
            raise ProtocolParityError(f"Unsupported container {key} count: {count}")
        saved = self.values
        for idx in range(count):
            if self.reading:
                items.append({})
            self.values = items[idx]
            fn(self, idx)
        self.values = saved

    def objects(self, key: str, type_name: str, fn: Callable[[Wire], None]) -> None:
        self.list_of(key, lambda w, i: w.obj("Value", f"item_{i}", type_name, fn))

    def finish(self) -> int:
        if self.reading and self.pos != len(self.body):
            raise ProtocolParityError(f"Unread trailing bytes: {len(self.body) - self.pos}")
        return 0


_SIMPLE_OPS: dict[str, Callable[[Wire, str], Any]] = {
    "wide": lambda w, k: w._string(k, "utf-16le", 2), "narrow": lambda w, k: w._string(k, "utf-8", 1),
    "date": lambda w, k: (w.header(k, TYPE_DATETIME), w.prim(k, "u64")),
    "tag_u32": lambda w, k: (w.constant_u16(f"{k}.$fieldTag", hash16(k)), w.prim(k, "u32")),
    "vec_i32": lambda w, k: w.list_of(k, lambda n, _: n.prim("Value", "i32")),
    "vec_wide": lambda w, k: w.list_of(k, lambda n, _: n._string("Value", "utf-16le", 2)),
    "tag_vec3": lambda w, k: (w.constant_u16(f"{k}.$fieldTag", hash16(k)),
                              w.obj(k, None, None, lambda n: n.fields("X:f32 Y:f32 Z:f32"))),
}


def build_who_are_you_frame(gst: int) -> bytes:
    if gst not in (1, 2):
        raise ProtocolParityError(f"Invalid GameServiceType: {gst}")
    return assemble_frame(STREAM_NETSTREAM, OP_WHO_ARE_YOU, struct.pack(
        "<IIIHQH", gst, WHO_ARE_YOU_ENC_KEY, WHO_ARE_YOU_ENC_KEY, WHO_ARE_YOU_TIME_TAG,
        WHO_ARE_YOU_SERVER_TIME, WHO_ARE_YOU_TAIL))


def parse_who_are_you_frame(frame: bytes) -> dict[str, Any]:
    total_len, stream_hash, body = parse_frame(frame, STREAM_NETSTREAM, OP_WHO_ARE_YOU)
    if total_len != 30 or len(body) != 24 or body[:2] == b"\x5d\x94":
        raise ProtocolParityError(f"Invalid WhoAreYou frame/body: {total_len}/{len(body)}")
    vals, trailing = decode_schema(
        lambda w: w.fields("gst:u32 enc_key:u32 dec_key:u32 server_time_tag:u16 server_time:u64 tail:u16"), body)
    if vals["server_time_tag"] != hash16("ServerTime") or vals["tail"] != WHO_ARE_YOU_TAIL:
        raise ProtocolParityError("Invalid WhoAreYou ServerTime tag or tail")
    return {**vals, "stream_hash": stream_hash, "body_hex": body.hex(), "trailing_bytes": trailing}


def schema_logon(w: Wire) -> None:
    w.fields("Result:u32 AccountId:wide Age:u32 Shutdown:u32 KickTime:u32 IsGm:bool8 IsBm:bool8 "
             "IsSpecificAccount:bool8 PlayerNotCreated:bool8 WorldName:wide WorldId:wide PaymentsUrl:wide "
             "OidAccount:u64")
    w.obj("ReturneeInfo", "ReturneeInfo", "Apple::ReturneeInfo", lambda r: r.fields(
        "IsReturnee:bool8 ReturnExpiration:date ReturneeGrade:u32 YesterdayFatigueUsed:u32 "
        "ReturnAttendCount:u32 SeedGrade:u32 LeaveDays:u32"))
    w.fields("IsMembership:bool8 MembershipExpiration:date Created:date BlockExpiration:date BlockType:u32 "
             "BlockReason:wide BlockGrade:u32 BlockGradeExpiration:date PortalId:wide PortalUserId:wide")
    w.obj("VipInfo", "VipInfo", "Apple::VipInfo", lambda v: v.fields(
        "VipPoint:u32 OldVipPoint:u32 BoostExpiredTime:wide VipPointUpdateTime:wide "
        "VipStep:wide IsReceived:bool8"))
    for k in ("AttendInfo", "SchoolAttendInfo"):
        w.obj(k, k, "Apple::AttendEventInfo", lambda a: a.fields(ATTEND_F))
    w.list_of("SchoolAttendV2Info", lambda e, i: (e.prim("Key", "u32"), e.obj(
        "Value", f"item_second_{i}", "Apple::AttendEventInfo", lambda a: a.fields(ATTEND_F))), TYPE_ASSOC_ARRAY)
    w.fields("SecondPasswordResetDateTime:date CardCollectionPoint:u32 CardCollectionGoldPoint:u32 "
             "CardCollectionMythPoint:u32")
    w.list_of("CardCollectionList", lambda c, i: (c._string("Key", "utf-16le", 2), c.obj(
        "Value", f"item_second_{i}", "Apple::CardCollectionCardInfo", lambda v: (
            v.fields("Count:u32 Level:u32"), v.obj(
                "AutoBattle", "AutoBattle", "Apple::CardCollectionCardInfo::AutoBattleInfo",
                lambda b: b.fields("WinCount:u32 DrawCount:u32 LoseCount:u32"))))), TYPE_ASSOC_ARRAY)
    w.objects("RedrawCardCollectionCards", "Apple::RedrawCardCollectionCardInfo",
              lambda r: r.fields("OidCard:u64 CardHash:u32 ExpirationTime:date RedrawCount:u32"))
    w.fields("ChannelType:u32 IsAnonymity:bool8")


def encode_account_option(account_id: int, option_json: str, enabled: bool, index: int,
                          props: LzmaProperties = OPTION_LZMA) -> bytes:
    raw_u16 = option_json.encode("utf-16le")
    comp = raw_lzma_compress(raw_u16, props)
    return encode_schema(lambda w: w.fields(OPT_SPEC), {
        "AccountId": account_id, "Envelope": f"{b64encode(comp).decode('ascii')}|{len(comp)}|{len(raw_u16)}",
        "Enabled": enabled, "Index": index})


def decode_account_option(body: bytes, props: LzmaProperties = OPTION_LZMA) -> dict[str, Any]:
    vals, trailing = decode_schema(lambda w: w.fields(OPT_SPEC), body)
    parts = vals["Envelope"].split("|")
    if len(parts) != 3:
        raise ProtocolParityError("Invalid AccountOption compression envelope")
    comp, comp_len, raw_len = b64decode(parts[0].encode("ascii"), validate=True), int(parts[1]), int(parts[2])
    if comp_len <= 0 or comp_len != len(comp) or raw_len < 2 or (raw_len & 1) != 0:
        raise ProtocolParityError("Invalid AccountOption compressed/raw lengths")
    opt_json = raw_lzma_decompress(comp, props, expected_bytes=raw_len).decode("utf-16le")
    return {"account_id": vals["AccountId"], "option_json": opt_json, "enabled": vals["Enabled"],
            "index": vals["Index"], "comp_len": comp_len, "raw_len": raw_len, "trailing_bytes": trailing}


def encode_event_config(field_name: str, payload: bytes, props: LzmaProperties = OPTION_LZMA) -> bytes:
    comp = raw_lzma_compress(payload, props)
    return (struct.pack("<HHHHI", hash16(field_name), TYPE_COMP_CFG, hash16("Buffer"), TYPE_ARRAY, len(comp))
            + comp + struct.pack("<II", len(comp), len(payload)) + props.encode())


def decode_event_config(field_name: str, body: bytes) -> tuple[bytes, LzmaProperties, int]:
    w = Wire(body=body)
    w.header(field_name, TYPE_COMP_CFG)
    w.header("Buffer", TYPE_ARRAY)
    buf_len = w.prim("BufferLen", "u32")
    comp, comp_len, raw_len = w.raw_bytes(buf_len), w.prim("CompLen", "u32"), w.prim("RawLen", "u32")
    props, trailing = LzmaProperties.decode(w.raw_bytes(5)), w.finish()
    if comp_len != buf_len:
        raise ProtocolParityError("EventConfig compressed length mismatch")
    return raw_lzma_decompress(comp, props, expected_bytes=raw_len), props, trailing


def schema_allow_switch_channel(w: Wire) -> None:
    w.fields("Result:u32 ChannelId:wide AccountId:wide SessionKey:wide")
    w.objects("StageServerAddresses", "AllM::Net::Address", lambda a: a.fields("Ip:narrow Port:u16"))
    w.fields("PrevChannelId:wide")


def schema_role_static(w: Wire) -> None:
    w.fields("AccountId:wide")
    w.obj("StaticInfo", "StaticInfo", "Apple::StaticPlayerInfo", lambda s: s.fields(
        "PlayerName:wide PlayerSerial:u64 PlayerGender:wide ClassType:wide CreatedDateTime:date "
        "DeletedDateTime:date IsDeleted:bool8"))


def _bnot(w: Wire, fmt_u: str, fmt_s: str, size: int) -> None:
    mask = (1 << (size * 8)) - 1
    if w.reading:
        inv = (~struct.unpack(fmt_u, w.raw_bytes(size))[0]) & mask
        val = w.values["Value"] = struct.unpack(fmt_s, struct.pack(fmt_u, inv))[0]
    else:
        val = w.values["Value"]
        w.raw_bytes(size, struct.pack(fmt_u, (~struct.unpack(fmt_u, struct.pack(fmt_s, val))[0]) & mask))
    if fmt_s == "<f" and not math.isfinite(float(val)):
        raise ProtocolParityError("Nonfinite encrypted float")


def _schema_encrypted_status(w: Wire) -> None:
    w.list_of("StringContainer", lambda lw, _: lw.fields("Value:narrow"))
    w.list_of("FloatContainer", lambda lw, _: _bnot(lw, "<I", "<f", 4))
    w.list_of("IntContainer", lambda lw, _: _bnot(lw, "<I", "<i", 4))
    w.list_of("BoolContainer", lambda lw, _: lw.prim("Value", "bool8"))
    w.list_of("VectorContainer", lambda lw, _: lw.fields("X:f32 Y:f32 Z:f32"))
    w.list_of("Int64Container", lambda lw, _: _bnot(lw, "<Q", "<q", 8))
    w.objects("KeyDataContainer", "Apple::Logic::KeyData",
              lambda kw: kw.fields("HashKey:u32 StatusType:wide Index:i32"))
    prev_hash = -1
    for entry in w.values["KeyDataContainer"]:
        kd, cname = entry["Value"], STATUS_CONTAINERS.get(entry["Value"]["StatusType"])
        if kd["HashKey"] <= prev_hash or cname is None or not (0 <= kd["Index"] < len(w.values[cname])):
            raise ProtocolParityError(f"Invalid status key/order/index: {kd}")
        prev_hash = kd["HashKey"]


def _schema_actor(w: Wire) -> None:
    w.fields("Serial:u32 ActionListId:wide ActorId:wide Position:tag_vec3 Direction:tag_vec3 "
             "Scale:tag_vec3 ObjectType:u32")
    w.obj("Buffs", "Buffs", "Apple::BuffContainer", lambda b: (b.objects(
        "List", "Apple::BuffInstance", lambda i: i.fields(
            "BuffId:wide Level:u32 Serial:u32 CasterSerial:u32 CasterOwnerSerial:u32 TargetSerial:u32 "
            "EndTime:date Duration:f32 RandomSeed:u32")), b.prim("NextSerial", "u32")))
    w.fields("DefaultActionId:wide RandomSeed:u32 Team:wide Level:u32 CollisionGroup:tag_u32 "
             "IsControllable:bool8 Hp:i64 MaxHp:i64 IsDead:bool8 Mp:i32 MaxMp:i32 PlayerSerial:u64 ClassType:wide")
    w.obj("CustomizingData", "CustomizingData", "Apple::CustomizingData", lambda c: (c.objects(
        "CustomizingPartDatas", "Apple::CustomizingData::CustomizingPartData", lambda p: p.fields(
            "PartType:wide SelectedMeshInfoIndex:i8 SelectedPart1ColorIndex:i8 SelectedPart2ColorIndex:i8")),
        c.prim("SelectedSkinColorIndex", "i32")))
    w.fields("TierAttackPower:u32 IsAwaken:bool8 AwakeningPoints:vec_i32 GameSps:vec_i32 "
             "GameOverClockSps:vec_i32 SelectedTitleIds:vec_wide")
    w.list_of("PetSerials", lambda p, _: p.fields("Key:u32 Value:u32"), TYPE_ASSOC_ARRAY)
    w.fields("VehicleHash:u32 VehicleSerial:u32 BaseStatusSkillLevel:i32 IsOvercome:bool8 "
             "CatalapisExModeUseCount:i32 IsBaseStatusChangedByBuff:bool8 TransformNpcHash:tag_u32")


def _schema_skill(s: Wire) -> None:
    s.fields("Id:wide Level:u32")
    s.objects("EventOptions", "Apple::EventOption", lambda e: (
        e.fields("Hash:u32 SkillId:wide SkillLevel:u32"),
        e.list_of("Params", lambda p, _: p.fields("Key:wide Value:f32"), TYPE_ASSOC_ARRAY),
        e.fields("ParentType:wide Serial:u32 UseInPvp:bool8 AbilityEffect:wide AbilityIncreaseValue:f32")))
    s.fields("BonusPoint:u32 OidSkill:u64 BonusCooldown:f32 CatalapisConsumeCount:i32 UseOverClockPoint:i16")


def _schema_render_item(iw: Wire) -> None:
    if not iw._string("ItemId", "utf-16le", 2):
        return
    iw.fields("OptionId:wide EnhanceLevel:i32 Durability:f32 IsVisible:bool8 IsBroken:bool8 "
              "GradeId:wide GivenName:wide")
    iw.list_of("ChannelColors", lambda c, _: c.fields("R:f32 G:f32 B:f32 A:f32"))
    iw.fields("PetInfoId:wide PetExp:i32")


def schema_scene_player(w: Wire) -> None:
    w.obj("Player", "Player", "Apple::Logic::Actor", _schema_actor)
    w.obj("Status", "Status", "Apple::Logic::EncryptedStatusContainer", _schema_encrypted_status)
    w.list_of("Skills", lambda tw, i: (tw.prim("Key", "u32"), tw.list_of("Value", lambda lw, j: lw.obj(
        "Value", f"item_{j}", "Apple::Skill", _schema_skill), TYPE_ARRAY, f"item_second_{i}")), TYPE_ASSOC_ARRAY)
    w.list_of("MinimumEquipRenderInfos", lambda ew, i: (
        ew.obj("Key", f"item_first_{i}", "pair", lambda kw: kw.fields("Tab:u16 Slot:u16")),
        ew.obj("Value", f"item_second_{i}", "Apple::RenderItem", _schema_render_item)), TYPE_ASSOC_ARRAY)
    w.fields("IsStageMaster:bool8 BenefitType:u32 SelectedSkillTabIndex:u16 IsMembership:bool8")
    w.list_of("SubAvatarSlots", lambda sw, i: (sw.prim("Key", "i32"), sw.list_of(
        "Value", lambda v, _: v.prim("Value", "i32"), TYPE_ARRAY, f"item_second_{i}")), TYPE_ASSOC_ARRAY)
    w.list_of("ImprintingSlots", None, TYPE_ASSOC_ARRAY)
    w.list_of("ItemEffectPeriods", lambda ew, i: (ew.prim("Key", "u32"), ew.obj(
        "Value", f"item_second_{i}", "Apple::ItemEffectPeriodInfo",
        lambda iw: iw.fields("ItemSdbHash:u32 ExpirationTime:date"))), TYPE_ASSOC_ARRAY)
    w.list_of("AvatarSetVisualEffectInfos", None)
    w.fields("VipStep:u32 GraduateMentorName:wide")


def encode_schema(fn: Callable[[Wire], None], payload: dict[str, Any]) -> bytes:
    w = Wire(values=payload)
    fn(w)
    return bytes(w.out)


def decode_schema(fn: Callable[[Wire], None], body: bytes) -> tuple[dict[str, Any], int]:
    w = Wire(body=body)
    fn(w)
    return w.values, w.finish()


def _fill(zero_s: str, false_s: str = "", empty_s: str = "", **kw: Any) -> dict[str, Any]:
    return {**dict.fromkeys(zero_s.split(), 0), **dict.fromkeys(false_s.split(), False),
            **dict.fromkeys(empty_s.split(), ""), **kw}


def sample_logon_payload() -> dict[str, Any]:
    ts = WHO_ARE_YOU_SERVER_TIME
    att = {"AttendTime": ts, "AttendCount": 3, "ContinueAttendCount": 2}
    return _fill(
        "Result Shutdown KickTime BlockExpiration BlockType BlockGrade BlockGradeExpiration "
        "SecondPasswordResetDateTime", "IsGm IsBm IsSpecificAccount PlayerNotCreated IsAnonymity", "BlockReason",
        AccountId="tester_01", Age=25, WorldName="KritikaLocal", WorldId="1", PaymentsUrl="http://127.0.0.1",
        OidAccount=10001, IsMembership=True, MembershipExpiration=ts, Created=ts, PortalId="local",
        PortalUserId="u10001", AttendInfo=att, SchoolAttendInfo=att, SchoolAttendV2Info=[{"Key": 1, "Value": att}],
        CardCollectionPoint=10, CardCollectionGoldPoint=5, CardCollectionMythPoint=1, ChannelType=1,
        ReturneeInfo=_fill("ReturneeGrade ReturnAttendCount SeedGrade LeaveDays", "IsReturnee",
                           ReturnExpiration=ts, YesterdayFatigueUsed=10),
        VipInfo={"VipPoint": 100, "OldVipPoint": 50, "BoostExpiredTime": "", "VipPointUpdateTime": "",
                 "VipStep": "1", "IsReceived": True}, CardCollectionList=[], RedrawCardCollectionCards=[])


def sample_scene_player_payload() -> dict[str, Any]:
    vec, z = {"X": 1.5, "Y": 0.0, "Z": -2.25}, {"X": 0.0, "Y": 1.0, "Z": 0.0}
    empties = ("SubAvatarSlots", "ImprintingSlots", "ItemEffectPeriods", "AvatarSetVisualEffectInfos")
    return _fill(
        "BenefitType SelectedSkillTabIndex", "", "GraduateMentorName", **dict.fromkeys(empties, []),
        IsStageMaster=True, IsMembership=True, VipStep=3,
        Player=_fill(
            "VehicleHash VehicleSerial CatalapisExModeUseCount TransformNpcHash",
            "IsDead IsOvercome IsBaseStatusChangedByBuff", "", Serial=101, ActionListId="Warrior_Action",
            ActorId="Hero_中文", Position=vec, Direction=z, Scale={"X": 1.0, "Y": 1.0, "Z": 1.0}, ObjectType=1,
            Buffs={"List": [], "NextSerial": 1}, DefaultActionId="Stand", RandomSeed=42, Team="PLAYER", Level=70,
            CollisionGroup=2, IsControllable=True, Hp=50000, MaxHp=50000, Mp=1000, MaxMp=1000, PlayerSerial=900001,
            ClassType="WARRIOR", CustomizingData={"CustomizingPartDatas": [], "SelectedSkinColorIndex": 0},
            TierAttackPower=12345, IsAwaken=True, AwakeningPoints=[{"Value": 10}], GameSps=[{"Value": 50}],
            GameOverClockSps=[{"Value": 5}], PetSerials=[], SelectedTitleIds=[{"Value": "T1"}],
            BaseStatusSkillLevel=1),
        Status={"StringContainer": [{"Value": "测试状态_UTF8"}], "FloatContainer": [{"Value": 1.25}],
                "IntContainer": [{"Value": 777}], "BoolContainer": [{"Value": True}], "VectorContainer": [vec],
                "Int64Container": [{"Value": 9999999999}], "KeyDataContainer": [
                    {"Value": {"HashKey": 10 + i * 10, "StatusType": st, "Index": 0}}
                    for i, st in enumerate(STATUS_CONTAINERS)]},
        Skills=[{"Key": 0, "Value": [{"Value": _fill("CatalapisConsumeCount UseOverClockPoint", Id="Slash",
            Level=5, EventOptions=[], BonusPoint=1, OidSkill=555, BonusCooldown=-0.5)}]}],
        MinimumEquipRenderInfos=[{"Key": {"Tab": 0, "Slot": 1}, "Value": _fill(
            "PetExp", "IsBroken", "GivenName PetInfoId", ItemId="Sword_01", OptionId="O1", EnhanceLevel=12,
            Durability=99.0, IsVisible=True, GradeId="S", ChannelColors=[{"R": 1, "G": 0.5, "B": 0.2, "A": 1}])}])


def run_offline_gate() -> dict[str, Any]:
    stages: dict[str, Any] = {}
    for gst, exp_hex in ((1, WHO_ARE_YOU_GST1_HEX), (2, WHO_ARE_YOU_GST2_HEX)):
        if parse_who_are_you_frame(build_who_are_you_frame(gst))["body_hex"] != exp_hex:
            raise ProtocolParityError(f"WhoAreYou GST={gst} golden hex mismatch")
        stages[f"who_are_you_gst{gst}"] = {"opcode": "0x945D", "golden_match": True, "trailing_bytes": 0}
    opt_json, ev_raw = '{"OP":[{"Name":"Lang","Value":"zh_CN_测试"}]}', b"event-config-payload" * 40
    opt_f = assemble_frame(STREAM_NETSTREAM, OP_ACCOUNT_OPTION, encode_account_option(10001, opt_json, False, 0))
    opt_dec = decode_account_option(parse_frame(opt_f, STREAM_NETSTREAM, OP_ACCOUNT_OPTION)[2])
    ev_dec, ev_props, ev_tr = decode_event_config(
        "CompressedSetEventInfos", encode_event_config("CompressedSetEventInfos", ev_raw))
    if opt_dec["option_json"] != opt_json or ev_dec != ev_raw or ev_props.encode() != OPTION_LZMA.encode():
        raise ProtocolParityError("Compressed login config round-trip mismatch")
    stages["account_option"] = {"opcode": "0x0867", "comp_len": opt_dec["comp_len"],
                                "raw_len": opt_dec["raw_len"], "trailing_bytes": opt_dec["trailing_bytes"]}
    stages["event_config_lzma"] = {"props_hex": ev_props.encode().hex(), "trailing_bytes": ev_tr}
    for name, op, fn, data in (
        ("log_on", OP_LOG_ON, schema_logon, sample_logon_payload()),
        ("allow_switch_channel", OP_ALLOW_SWITCH_CHANNEL, schema_allow_switch_channel, {
            "Result": 0, "ChannelId": "ch_01", "AccountId": "tester_01", "SessionKey": "sess_01",
            "StageServerAddresses": [{"Value": {"Ip": "127.0.0.1", "Port": 4331}}], "PrevChannelId": ""}),
        ("role_static", OP_ROLE_STATIC, schema_role_static, {"AccountId": "tester_01", "StaticInfo": {
            "PlayerName": "剑魔_测试", "PlayerSerial": 900001, "PlayerGender": "MALE", "ClassType": "WARRIOR",
            "CreatedDateTime": WHO_ARE_YOU_SERVER_TIME, "DeletedDateTime": 0, "IsDeleted": False}}),
        ("enter_town_snapshot", OP_SCENE_PLAYER, schema_scene_player, sample_scene_player_payload())):
        body = encode_schema(fn, data)
        _, _, parsed = parse_frame(assemble_frame(STREAM_NETSTREAM, op, body), STREAM_NETSTREAM, op)
        _, tr = decode_schema(fn, parsed)
        stages[name] = {"opcode": f"0x{op:04X}", "bytes": len(body), "trailing_bytes": tr}
    login_tr = sum(v["trailing_bytes"] for k, v in stages.items() if k != "enter_town_snapshot")
    scene_tr = stages["enter_town_snapshot"]["trailing_bytes"]
    return {"mode": "offline", "passed": login_tr == 0 and scene_tr == 0, "login_chain_trailing_bytes": login_tr,
            "enter_town_snapshot_trailing_bytes": scene_tr, "lzma_contract_passed": True, "stages": stages}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("offline",), default="offline")
    parser.add_argument("--output", type=Path)
    args, report = parser.parse_args(argv), run_offline_gate()
    rendered = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output:
        args.output.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
