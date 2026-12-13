#!/usr/bin/env python3
"""Real prepared combat/VFX assets through the installed combination entry point, on a throwaway installation."""

import argparse, hashlib, json, shutil, tempfile
from pathlib import Path
from p6_assets import digest
from p6_combo import combo, PROFILES


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for n in ("source", "combat", "vfx"):
        p.add_argument("--" + n, required=True, type=Path)
    a = p.parse_args()
    profile = "flagship-144hz-rtx"
    with tempfile.TemporaryDirectory() as t:
        t = Path(t)
        game = t / "game"
        stage = t / "prepared"
        home = game / "kritika_test"
        (home / "profiles/p6").mkdir(parents=True)
        shutil.copytree(a.combat, stage / "combat")
        shutil.copytree(a.vfx, stage / PROFILES[profile])
        files = json.loads((a.combat / "combat-feel.manifest.json").read_bytes())["files"]
        for r in files:
            dest = game / "Resource" / r["path"]
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(a.source / r["path"], dest)
        for r in json.loads((a.vfx / "manifest.json").read_bytes())["files"]:
            dest = game / "Resource" / r["path"]
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(a.source / r["path"], dest)
        (home / "profiles/p6" / (profile + ".xml")).write_bytes(
            (
                Path(__file__).resolve().parents[1] / "kritika_test/profiles/p6" / (profile + ".xml")
            ).read_bytes()
        )
        (home / "launcher-profile.txt").write_bytes(b"existing\r\n")
        (home / "option.xml").write_bytes(b"synthetic unrelated user options")
        (home / "systemconfig.xml").write_bytes(b"synthetic gateway and audio settings")

        def assert_assets(side):
            for r in files:
                assert digest((game / "Resource" / r["path"]).read_bytes()) == r[side + "Sha256"]

        for _ in range(2):
            combo(game, stage, profile, False)
            assert_assets("overlay")
            assert (home / "launcher-profile.txt").read_text().strip() == profile
        for _ in range(2):
            combo(game, stage, profile, True)
            assert_assets("original")
            assert (home / "launcher-profile.txt").read_bytes() == b"existing\r\n"
        assert (home / "option.xml").read_bytes() == b"synthetic unrelated user options"
        assert (home / "systemconfig.xml").read_bytes() == b"synthetic gateway and audio settings"
        print(
            json.dumps(
                {
                    "actual_combat_files": len(files),
                    "applications": 2,
                    "rollbacks": 2,
                    "unrelated_changes": 0,
                }
            )
        )


if __name__ == "__main__":
    main()
