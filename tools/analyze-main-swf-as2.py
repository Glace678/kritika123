#!/usr/bin/env python3
"""Summarise selected AS2/AVM1 references in unmodified local FWS/CWS movies.
Read-only: no AVM execution, decompilation output, Flash player, or imports from the movie.
Offsets are in the expanded SWF (including its 8-byte header), NOT offsets in a CWS file.
"""

import argparse
import hashlib
import json
import struct
import sys
import zlib
from pathlib import Path

from as2_graph import compact
from swf_ui_records import LIMIT, BadMovie, expand
from swf_ui_timeline import Analysis


def analyse(raw):
    b = expand(raw)
    bits = b[8] >> 3
    start = 8 + (5 + 4 * bits + 7) // 8 + 4
    if not 1 <= bits <= 31 or start > len(b) - 2:
        raise BadMovie("invalid stage header")
    # First pass identifies even backward branch targets before binding constants.
    first = Analysis(b)
    first.timeline(start, len(b))
    a = Analysis(b, first.targets)
    del first
    a.timeline(start, len(b))
    return {
        "sha256": hashlib.sha256(raw).hexdigest(),
        "version": b[3],
        "expanded_bytes": len(b),
        "tags": {str(k): n for k, n in sorted(a.tags.items()) if k in (12, 39, 59)},
        "action_records": a.count,
        "pool_entries": a.pools,
        "opcodes": {f"0x{k:02X}": n for k, n in sorted(a.ops.items())},
        "references": a.refs,
        "notes": a.notes,
        "ui_event_graph": a.graph.output(),
        "limits": (
            "Static references, not runtime traces; no button/clip event handlers or "
            "host implementations are executed/inferred."
        ),
    }


def verify_linked_panel_graph(action, tag, movie, push):
    # Class linkage can associate a panel; a same-named constant alone must not create a call.
    def integer(v):
        return action(0x96, b"\x07" + struct.pack("<i", v))

    def sym(name):
        return push(name) + action(0x1C)

    def method(owner, name):
        return sym(owner) + push(name) + action(0x52)

    ext = (
        push("ignored")
        + push("RequestMail")
        + integer(2)
        + method("ExternalInterface", "call")
        + action(0x17)
    )
    cb = push("OnMailContents") + integer(1) + method("ExternalInterface", "addCallback") + action(0x17)
    wrapper = (
        push("arg")
        + push("RequestMailOpen")
        + integer(2)
        + action(0x42)
        + integer(99)
        + integer(2)
        + method("utils.ProtocolUtil", "callExternalInterface")
        + action(0x17)
    )
    fake = (
        push("ExternalInterface.call")
        + action(0x17)
        + sym("dynamicEvent")
        + integer(1)
        + method("ExternalInterface", "call")
    )
    exp = tag(56, struct.pack("<HH", 1, 5) + b"MailBoxPanel\0")
    sprite = tag(39, struct.pack("<HH", 5, 1) + tag(0))
    placed = tag(26, b"\x22" + struct.pack("<HH", 1, 5) + b"mailButton\0")
    init = tag(59, struct.pack("<H", 5) + ext + cb + wrapper + fake + b"\0")
    report = analyse(movie(exp + sprite + placed + tag(43, b"inbox\0") + init + tag(0)))["ui_event_graph"]
    sites = report["sites"]
    assert len(sites) == 4 and report["frame_labels"] == 1
    a, b, c, d = sites
    assert (a["symbol"], a["host_payload_argc"], a["frame_label"]) == ("RequestMail", 1, "inbox") and a[
        "placed_instances"
    ][0]["instance"] == "mailButton"
    assert b["kind"] == "host.callback_registration" and b["host_payload_argc"] is None
    assert c["symbol"] == "RequestMailOpen" and c["host_payload_argc"] == 1
    assert d["symbol"] is None
    table = compact(report)
    cols = table["columns"]
    row = table["sites"][0]
    assert (
        table["symbols"][row[cols.index("symbol")]] == "RequestMail"
        and table["panels_by_bit"][row[1].bit_length() - 1] == "mail"
    )


def test():
    def action(op, p=b""):
        return bytes([op]) + (struct.pack("<H", len(p)) + p if op >= 128 else b"")

    def tag(t, p=b""):
        return (
            struct.pack("<H", t << 6 | len(p)) if len(p) < 63 else struct.pack("<HI", t << 6 | 63, len(p))
        ) + p

    def movie(tags):
        b = b"\x08\0" + struct.pack("<HH", 256, 1) + tags
        return b"FWS\x08" + struct.pack("<I", len(b) + 8) + b

    pool = action(0x88, struct.pack("<H", 2) + b"_level0\0log\0")
    act = pool + action(0x96, b"\x08\0") + action(0x1C) + action(0x96, b"\x08\x01") + action(0x4E) + b"\0"
    fn = action(0x9B, b"RunActivate\0\0\0" + struct.pack("<H", len(act))) + act + b"\0"
    nested = tag(39, struct.pack("<HH", 5, 1) + tag(59, b"\x05\0" + fn) + tag(0))
    plain = movie(nested + tag(0))
    cws = b"CWS" + plain[3:8] + zlib.compress(plain[8:])
    for s in (plain, cws):
        r = analyse(s)
        assert (
            r["tags"] == {"39": 1, "59": 1}
            and r["references"]["_level0.log"]["GetMember path"]["count"] == 1
        )
        assert r["references"]["RunActivate"]["function definition"]["count"] == 1
    # Exercise host crossings and distinguish a literal declaration from an actual call.
    push = lambda s: action(0x96, b"\x00" + s.encode() + b"\x00")
    zero = action(0x96, b"\x07" + struct.pack("<i", 0))
    bridge = (
        zero + push("ExternalInterface") + action(0x1C) + push("addCallback") + action(0x52) + action(0x17)
    )
    visible = push("_level0") + action(0x1C) + push("_visible") + zero + action(0x4F)
    urls = action(0x83, b"FSCommand:synthetic\0unused\0")
    probe = analyse(movie(tag(12, bridge + visible + urls + b"\0") + tag(0)))["references"]
    assert (
        probe["ExternalInterface"]["method receiver"]["count"] == 1
        and probe["addCallback"]["CallMethod"]["count"] == 1
    )
    assert (
        probe["_visible"]["SetMember"]["count"] == 1 and probe["fscommand"]["GetURL command"]["count"] == 1
    )
    for bad in (
        plain[:-1],
        cws + b"extra",
        movie(tag(12, action(0x96, b"\xff")) + tag(0)),
        movie(tag(39, b"\0\0") + tag(0)),
        movie(tag(12, action(0x9B, b"x\0\0\0\xff\xff")) + tag(0)),
    ):
        try:
            analyse(bad)
        except (BadMovie, zlib.error):
            pass
        else:
            raise AssertionError("invalid movie accepted")

    verify_linked_panel_graph(action, tag, movie, push)
    return {"self_test": True}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--swf", type=Path)
    p.add_argument("--self-test", action="store_true")
    p.add_argument("--compact", action="store_true", help="Deduplicate repeated symbols in --graph-json")
    p.add_argument(
        "--graph-json",
        type=Path,
        help="Write the static graph only (JSON), keeping stdout summary small",
    )
    a = p.parse_args()
    if a.compact and not a.graph_json:
        p.error("--compact needs --graph-json")
    if a.graph_json and not a.swf:
        p.error("--graph-json needs --swf")
    if not a.self_test and not a.swf:
        p.error("use --self-test or --swf PATH")
    try:
        result = test() if a.self_test else {}
        if a.swf:
            if not 14 <= a.swf.stat().st_size <= LIMIT:
                raise BadMovie("input outside size limit")
            result["movie"] = analyse(a.swf.read_bytes())
            if a.graph_json:
                if a.graph_json.resolve() == a.swf.resolve():
                    raise BadMovie("graph path equals input")
                graph = result["movie"].pop("ui_event_graph")
                graph["movie_sha256"] = result["movie"]["sha256"]
                a.graph_json.write_text(
                    json.dumps(
                        compact(graph) if a.compact else graph, ensure_ascii=False, separators=(",", ":")
                    )
                    + "\n",
                    encoding="utf-8",
                )
                result["movie"]["graph_summary"] = {
                    "sites": len(graph["sites"]),
                    "panels": graph["panel_counts"],
                    "by_kind": graph["by_kind"],
                }
        print(json.dumps(result, indent=2))
    except (ValueError, OSError, zlib.error) as e:
        print(f"analysis refused: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
