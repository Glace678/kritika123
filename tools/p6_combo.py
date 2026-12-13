"""One user operation for previously verified, disjoint overlays and a named physics profile."""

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
    m, _ = combat.manifest_at(bundle)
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
            restore_combo(game, root, vfx, vbackup, cbackup, pref, snapshot, prior)
            return
        if not (home / "profiles/p6" / (profile + ".xml")).is_file():
            raise ValueError("P6 profile was not installed")
        if pref.exists() and pref.stat().st_size > 256:
            raise ValueError("unexpected local preferences")
        if prior is None:
            for row in vf:
                if digest(combat.checked(root, row["path"]).read_bytes()) != row["before"]:
                    raise ValueError("cannot adopt a pre-installed unrelated VFX overlay")
            combat.check_destination(game, combat.manifest_at(bundle)[1]["files"])
            prior = {
                "id": identifier,
                "existed": pref.is_file(),
                "prior": pref.read_bytes().hex() if pref.is_file() else "",
                "vfx": False,
                "combat": False,
            }
            combat.atomic_write(snapshot, js(prior))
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
