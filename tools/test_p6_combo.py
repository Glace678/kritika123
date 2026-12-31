#!/usr/bin/env python3
"""【模块职责】使用已准备的真实自有视觉包和 VFX 包复核组合应用/还原。
【上下游】隔离新安装副本及既有 P6 进入点，不启动商业客户端。
【不变量】备份缺失或中断时严格区分当前确实变更与尚未开始；不动原用户选项。
【复核】原正常两次应用、两次还原，实际备份暂不可用的拒收与恢复。"""

import argparse, hashlib, json, shutil, tempfile
from pathlib import Path
from p6_assets import digest
from p6_combo import combo, PROFILES


def resource_state(game):
    return {f.relative_to(game).as_posix(): digest(f.read_bytes())
            for f in sorted((game / "Resource").rglob("*")) if f.is_file()}


def exercise_missing_backup(game, stage, profile, case):
    home = game / "kritika_test"
    snapshot = home / "p6-combo-backups/active.json"
    vfx = stage / PROFILES[profile]
    combat = stage / "combat"
    vbackup = home / "p6-combo-backups" / ("vfx-" + digest((vfx / "manifest.json").read_bytes()))
    cbackup = home / "combat_feel_backups" / digest((combat / "combat-feel.manifest.json").read_bytes())
    pref = home / "launcher-profile.txt"
    originals = resource_state(game)
    combo(game, stage, profile, False)
    historical_intent = json.loads(snapshot.read_bytes())
    applied = resource_state(game)
    assert applied != originals
    if case == "unstarted":
        combo(game, stage, profile, True)
        assert resource_state(game) == originals
        historical_intent["combat"] = False
        snapshot.write_text(json.dumps(historical_intent), encoding="utf-8")
        held = vbackup.with_name(vbackup.name + "-private-held")
        vbackup.rename(held)
        combo(game, stage, profile, True)
        assert not snapshot.exists() and resource_state(game) == originals
        assert pref.read_bytes() == b"existing\r\n"
        held.rename(vbackup)
        print("ordinary unstarted layer with absent backup safely restored")
        return
    backup = vbackup if case == "missing-vfx" else cbackup
    held = backup.with_name(backup.name + "-private-held")
    backup.rename(held)
    before_pref = pref.read_bytes()
    before_snapshot = snapshot.read_bytes()
    try:
        try:
            combo(game, stage, profile, True)
        except ValueError:
            assert snapshot.read_bytes() == before_snapshot
            assert resource_state(game) == applied and pref.read_bytes() == before_pref
        else:
            raise AssertionError("missing backup incorrectly reported restore success: " + case)
    finally:
        held.rename(backup)
    combo(game, stage, profile, True)
    assert not snapshot.exists() and resource_state(game) == originals
    assert pref.read_bytes() == b"existing\r\n"
    assert (home / "option.xml").read_bytes() == b"synthetic unrelated user options"
    assert (home / "systemconfig.xml").read_bytes() == b"synthetic gateway and audio settings"
    print("ordinary missing backup refused atomically and restored after recovery: " + case)


def exercise_ordinary(game, stage, profile, home, files):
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


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for n in ("source", "combat", "vfx"):
        p.add_argument("--" + n, required=True, type=Path)
    p.add_argument(
        "--case", choices=("ordinary", "missing-vfx", "missing-combat", "unstarted"), default="ordinary"
    )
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

        if a.case != "ordinary":
            exercise_missing_backup(game, stage, profile, a.case)
            return

        exercise_ordinary(game, stage, profile, home, files)

if __name__ == "__main__":
    main()
