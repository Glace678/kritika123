"""【模块职责】组合自有独立资源差异包和具名配置，处理应用及正常还原。
【上下游】用户指定的独立安装副本、P6包、视觉包及配置；保持其余选项不变。
【不变量】未完成或缺失必要备份不能被误认为还原成功；原有内容必须由既有摘要证明。
【修改指南】用普通私有文件真实应用、重试、中断、还原；原版可执行程序不运行。"""

import argparse, json
from pathlib import Path
import combat_feel_install as combat
from p6_assets import exclusive, js, switch, digest, inspect_package

PROFILES = {
    "flagship-144hz-rtx": "ultra-clarity",
    "esports-240hz-lowlatency": "esports-144hz",
    "balanced-120hz-physx": "cinematic-impact",
    "handheld-60hz-eco": "esports-144hz",
}


def apply_combo(game, root, vfx, vbackup, bundle, cbackup, snapshot, prior, pref, chosen):
    vdone = False
    cdone = False
    try:
        prior["vfx"] = True
        combat.atomic_write(snapshot, js(prior))
        switch(root, vfx, vbackup)
        vdone = True
        prior["combat"] = True
        combat.atomic_write(snapshot, js(prior))
        combat.apply(game, bundle)
        cdone = True
        combat.atomic_write(pref, chosen)
    except BaseException:
        # Never disturb an unrelated P4 backup, original user options or immutable native meshes.
        if cdone:
            combat.rollback(game, cbackup)
        if vdone:
            switch(root, vfx, vbackup, True)
        raise


def restore_combo(game, root, vfx, vbackup, cbackup, pref, snapshot, prior):
    if not prior:
        return
    if prior.get("vfx") and vbackup.is_dir():
        switch(root, vfx, vbackup, True)
    if prior.get("combat") and cbackup.is_dir():
        combat.rollback(game, cbackup)
    if prior["existed"]:
        combat.atomic_write(pref, bytes.fromhex(prior["prior"]))
    else:
        pref.unlink(missing_ok=True)
    snapshot.unlink()
    return


def check_missing_backups(game, root, vfx_rows, combat_rows, vbackup, cbackup, prior):
    if not prior:
        return
    # Intent is recorded before backup creation. A missing backup is harmless only
    # when that entire layer still has its original bytes.
    if prior.get("vfx") and not vbackup.is_dir():
        for row in vfx_rows:
            current = combat.checked(root, row["path"]).read_bytes()
            if digest(current) != row["before"]:
                raise ValueError("missing VFX backup for changed resource: " + row["path"])
    if prior.get("combat") and not cbackup.is_dir():
        combat.check_destination(game, combat_rows)


def begin_combo(game, root, vfx_rows, combat_rows, identifier, pref, snapshot):
    for row in vfx_rows:
        if digest(combat.checked(root, row["path"]).read_bytes()) != row["before"]:
            raise ValueError("cannot adopt a pre-installed unrelated VFX overlay")
    combat.check_destination(game, combat_rows)
    prior = {
        "id": identifier,
        "existed": pref.is_file(),
        "prior": pref.read_bytes().hex() if pref.is_file() else "",
        "vfx": False,
        "combat": False,
    }
    combat.atomic_write(snapshot, js(prior))
    return prior


def combo(game, prepared, profile, restore):
    game = combat.root(game)
    prepared = combat.root(prepared)
    root = game / "Resource"
    home = game / "kritika_test"
    pref = combat.checked(game, "kritika_test/launcher-profile.txt")
    backup = home / "p6-combo-backups"
    backup.mkdir(exist_ok=True)
    snapshot = backup / "active.json"
    vfx = prepared / PROFILES[profile]
    # Guard independently hashed stores. Skeleton QA is inspect-only unless a reviewer applies a verified native patch separately.
    bundle = prepared / "combat"
    m, combat_spec = combat.manifest_at(bundle)
    combat_rows = combat_spec["files"]
    vf = inspect_package(vfx)
    vhash = digest((vfx / "manifest.json").read_bytes())
    cbackup = home / "combat_feel_backups" / digest(m)
    vbackup = backup / ("vfx-" + vhash)
    identifier = {"profile": profile, "vfx": vhash, "combat": digest(m)}
    chosen = (profile + "\n").encode()
    with exclusive(backup / "transaction.lock"):
        prior = json.loads(snapshot.read_bytes()) if snapshot.exists() else None
        if prior and prior["id"] != identifier:
            raise ValueError("roll back the active combo before changing profile")
        if (
            prior
            and pref.exists()
            and pref.read_bytes().strip() not in (chosen.strip(), bytes.fromhex(prior["prior"]).strip())
        ):
            raise ValueError("local launcher preference changed; preserve it before continuing")
        if restore:
            check_missing_backups(game, root, vf, combat_rows, vbackup, cbackup, prior)
            restore_combo(game, root, vfx, vbackup, cbackup, pref, snapshot, prior)
            return
        if not (home / "profiles/p6" / (profile + ".xml")).is_file():
            raise ValueError("P6 profile was not installed")
        if pref.exists() and pref.stat().st_size > 256:
            raise ValueError("unexpected local preferences")
        if prior is None:
            prior = begin_combo(game, root, vf, combat_rows, identifier, pref, snapshot)
        apply_combo(game, root, vfx, vbackup, bundle, cbackup, snapshot, prior, pref, chosen)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("operation", choices=["apply", "rollback"])
    p.add_argument("--game-root", type=Path, required=True)
    p.add_argument("--prepared", type=Path, required=True)
    p.add_argument("--profile", choices=sorted(PROFILES), required=True)
    a = p.parse_args()
    combo(a.game_root, a.prepared, a.profile, a.operation == "rollback")
    print(
        "P6",
        a.operation,
        "verified; skeleton state = inspect-only; personal option/systemconfig untouched",
    )
