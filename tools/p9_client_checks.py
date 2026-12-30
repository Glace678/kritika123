"""Offline asset contracts, rollback checks and plaintext synthetic GKPA fixture."""

import argparse
import json
from pathlib import Path
import shutil
import struct
import sys
import xml.etree.ElementTree as ET
from tempfile import TemporaryDirectory

from p9_bundle import digest, exercise, js, stage, transfer
from p9_shader_packager import build as shaders, replace, check
from p9_map_water_unlocker import safe_wall, build as maps
from p9_weather_atmosphere_compiler import PRESETS, build as preset
from p9_water_fx import compile_fx
from p9_combat_impact_compiler import build as impact


def test_pairs(work):
    pair = 23
    payload = b"plain source"
    alp = b"GKPA" + struct.pack("<HI", 3, pair) + payload
    head = b"GKPA" + struct.pack("<HQBIB", 4, 20, 0, pair, 1)
    directory = b"DGKP" + struct.pack("<HIIH", 1, 0, 1, 0)
    field = "Water.fx".encode("utf-16le")
    file = (
        b"FGKP"
        + struct.pack("<HB5xIIIHHIIH", 4, 0, 10, len(payload), len(payload), 0, 0, 0, 0, len(field) // 2)
        + field
    )
    header = head + directory + file
    new = replace(alp, header, {"Water.fx": (payload, b"new source")})
    assert check(*new)["water.fx"]["data_offset"] == len(alp)
    src = work / "pair"
    src.mkdir()
    package = work / "archive"
    pairs = {n: (a, b) for n, a, b in zip(["Shaders.alp", "Shaders.alph"], [alp, header], new)}
    for n, (a, _) in pairs.items():
        (src / n).write_bytes(a)
    stage(package, pairs)
    receipt = exercise(src, package, work / "archive-back")
    corrupted = header[:14] + b"\x01" + header[15:]
    try:
        replace(alp, corrupted, {})
    except ValueError:
        pass
    else:
        raise AssertionError("accepted opaque index")
    return dict(synthetic_plain=receipt, opaque_rejected=True, actual_engine_pair_tested=False)


def test_geometry():
    name = "/collisionbox/shore.modelinfo"
    shape = [5, 5, 6, 6]
    delta = lambda x, z: 0.7
    assert safe_wall(name, shape, [], [10, 10], delta, 1.2)
    for bad in ["gate", "portal", "boundary", "ruler", "boss", "building", "house", "arena"]:
        assert not safe_wall(name + bad, shape, [], [10, 10], delta, 1.2)
    for box, blocked, depth in [
        ([1, 1, 2, 2], [], 0.5),
        (shape, [[5.5, 4, 7, 6]], 0.5),
        (shape, [], 1.21),
    ]:
        assert not safe_wall(name, box, blocked, [10, 10], lambda x, z: depth, 1.2)


def xml_compaction_literals(work, version):
    from p9_turbo_v4_compiler import compact, turbo3
    v3 = turbo3()
    raw = (
        b'<r><Message><![CDATA[type="Apple::Sdb::Effectinfo"]]></Message>'
        b'<Literal value=\'type="Apple::Sdb::Effectinfo"\'/>'
        b'<Space xml:space="preserve">  <Child/>  </Space>'
        b'<Scale type="float" value="1.2500"/></r>'
    )
    if version == "v4":
        raw = raw.replace(b'Effectinfo"]]', b'Effectinfo" > <]]', 1)
    original = ET.fromstring(raw)
    if version == "v3":
        source, target = work / "source.xml", work / "output.xml"
        source.write_bytes(raw)
        v3.process_one_xml((str(source), str(target)))
        updated = target.read_bytes()
        assert source.read_bytes() == raw
    else:
        updated, changes = compact(raw, v3)
        assert changes == 1
    actual = ET.fromstring(updated)
    assert actual.findtext("Message") == original.findtext("Message"), "literal CDATA changed"
    assert actual.find("Literal").get("value") == original.find("Literal").get("value"), (
        "literal attribute changed"
    )
    assert actual.find("Space").text == "  " and actual.find("Space/Child").tail == "  ", (
        "preserved spacing changed"
    )
    if version == "v4":
        assert actual.find("Scale").get("value") == "1.25"
    print("OWNED_XML_COMPACTION literal CDATA/attributes/space preserved", version)


def run(kit, work, reports):
    reports.mkdir(parents=True, exist_ok=True)
    result = {"gkpa": test_pairs(work)}
    test_geometry()
    result["bbox_cases"] = 12
    src = work / "resource"
    shutil.copytree(kit / "database_all_32_classes", src / "Common/Database")
    shutil.copytree(kit / "fx_samples", src, dirs_exist_ok=True)
    fx = compile_fx(src, work / "effects")
    result["water_effects"] = dict(
        templates=fx, replay=exercise(src, work / "effects", work / "effects-back")
    )
    folder = work / "impact"
    audit = impact(kit, folder)
    counts = exercise(src, folder, work / "actions-back")
    for row in audit:
        f = src / "Common/Database/Action/Player" / (row["name"] + ".xml")
        assert row["before"] == digest(f.read_bytes())
        row["verified_restored"] = True
    aoe = "AoeVisualInfo.xml"
    assert (src / "Common/Database" / aoe).read_bytes() == (
        kit / "database_all_32_classes" / aoe
    ).read_bytes()
    impact_summary = dict(classes=audit, apply_apply_restore_restore=counts, aoe_identical=True)
    (reports / "P9_COMBAT_FEEL_32CLASS_AUDIT.json").write_bytes(js(impact_summary))
    result["impact"] = [len(audit), sum(r["stats"]["eligible"] for r in audit), counts]
    m = work / "maps"
    shutil.copytree(kit / "maps/sample_water_maps", m)
    result["maps"] = maps(m, work / "navigation")
    result["weather"] = {}
    for name in PRESETS:
        rows = preset(m, work / name, name)
        result["weather"][name] = exercise(m, work / name, work / (name + "-back"))
        assert len(rows) == len(result["maps"])
    root = work / "shaders"
    shutil.copytree(kit / "shaders_extracted", root)
    for name in ("gpu-max", "intel-eco"):
        rows = shaders(root, work / name, name)
        assert len(rows) == 9
        counts = exercise(root, work / name, work / (name + "-back"))
        result[name] = dict(replay=counts, FXC=False)
        f = root / "Water/Wave.fx"
        old = f.read_bytes()
        f.write_bytes(old + b"// local edit")
        try:
            transfer(root, work / name, work / (name + "-back"))
        except ValueError:
            pass
        else:
            raise AssertionError("failed to protect modified shader")
        f.write_bytes(old)
    result["local_edit_protected"] = True
    (reports / "P9_CLIENT_REPLAY.json").write_bytes(js(result))
    print(result["impact"], result["gpu-max"], result["weather"])


if __name__ == "__main__":
    if sys.argv[1:] in (["--xml-compaction-v3"], ["--xml-compaction-v4"]):
        with TemporaryDirectory() as temp:
            xml_compaction_literals(Path(temp), sys.argv[1][-2:])
        raise SystemExit(0)
    p = argparse.ArgumentParser()
    p.add_argument("kit", type=Path)
    p.add_argument("reports", type=Path)
    a = p.parse_args()
    with TemporaryDirectory() as temp:
        run(a.kit, Path(temp), a.reports)
