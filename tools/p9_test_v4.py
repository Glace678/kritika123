"""Two-tier through-entry-point checks with scratch copies of the supplied files only."""

from pathlib import Path
import argparse
from tempfile import TemporaryDirectory
import shutil
import json

from p9_audio_mix import Mixer
from p9_bundle import exercise, js
from p9_layers import apply
from p9_turbo_v4_compiler import build, compact, audit_table


def check(kit, root):
    src = root / "resources"
    shutil.copytree(kit / "database_all_32_classes", src / "Common/Database")
    shutil.copytree(kit / "fx_samples", src, dirs_exist_ok=True)
    maps = shutil.copytree(kit / "maps/sample_water_maps", root / "maps")
    shaders = shutil.copytree(kit / "shaders_extracted", root / "shaders")
    roots = [src, maps, shaders]
    stats = {}
    for tier in ("intel-eco", "gpu-max"):
        pack = root / tier
        backup = root / ("bk-" + tier)
        stats[tier] = build(kit, pack, tier, "rainstorm-wet")
        result = [apply(roots, pack, backup, False), apply(roots, pack, backup, False)]
        first = result[0]
        assert first["resources"] > 250 and first["shaders"] == 9 and first["maps"] == 3
        assert sum(result[1].values()) == 0
        changed = shaders / "Water/Water.fx"
        previous = changed.read_bytes()
        changed.write_bytes(previous + b"// owner edit")
        try:
            apply(roots, pack, backup, True)
        except ValueError:
            pass
        else:
            raise AssertionError("owner edit overwritten")
        assert changed.read_bytes().endswith(b"owner edit")
        changed.write_bytes(previous)
        result += [apply(roots, pack, backup, True), apply(roots, pack, backup, True)]
        assert result[:2] == result[2:]
        stats[tier]["apply_repeat_rollback_repeat"] = result
        cfg = json.loads((pack / "audio.json").read_bytes())
        voices = []
        mixer = Mixer(cfg)
        sink = lambda *args: voices.append(args)
        assert mixer.play("ex:impact", 0, 180, sink)
        assert not mixer.play("ex:impact", 10, 160, sink)
        assert 0.4 < mixer.gain(12) < 0.5 and mixer.gain(400) == 1
        for i in range(80):
            mixer.play("sprint:water", 500 + i * 100, 50000, sink)
        assert len(mixer.active) == cfg["max_voices"]
        stats[tier]["audio"] = dict(
            banks=cfg["banks_checked"],
            voice_cap=len(mixer.active),
            rebound=mixer.gain(400),
            native_event_names=False,
        )
    fixture = b'<a><Position value="(-0.000000, 1.000000, 1.23400)"/><Label value="1.000000"/></a>'
    now, n = compact(fixture)
    assert n == 3 and b"(-0, 1, 1.234)" in now and b'Label value="1.000000"' in now
    assert compact(now) == (now, 0)
    data = src / "Common/Database"
    stats["numeric"] = audit_table(data, root / "compact")
    stats["numeric"]["roundtrip"] = exercise(data, root / "compact", root / "cbk")
    return stats


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("kit", type=Path)
    p.add_argument("out", type=Path)
    a = p.parse_args()
    with TemporaryDirectory() as tmp:
        stats = check(a.kit, Path(tmp))
    a.out.write_bytes(js(stats))
    print(
        "PASS two tiers, eight combined transfers, audio limits, conflict guard and numeric XML rollback"
    )
