#!/usr/bin/env python3
"""Audit and build a local combat-feel overlay, apply with backup, or roll it back."""

import argparse
import json
from pathlib import Path
import sys

import combat_feel_install as installer
from combat_feel_overlay import REPO, build, parse_rules


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(required=True, dest="command")
    make = commands.add_parser("build")
    make.add_argument("--resource", type=Path, required=True)
    make.add_argument("--overlay", type=Path, required=True)
    make.add_argument("--rules", type=Path, default=REPO / "config/combat-feel-rules.json")
    apply = commands.add_parser("apply")
    apply.add_argument("--game-root", type=Path, required=True)
    apply.add_argument("--overlay", type=Path, required=True)
    back = commands.add_parser("rollback")
    back.add_argument("--game-root", type=Path, required=True)
    back.add_argument("--backup", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.command == "build":
        source = installer.root(args.resource)
        patches, report = build(source, parse_rules(args.rules))
        outcome = installer.emit(source, args.overlay, patches, report)
        print(
            json.dumps(
                {
                    "actionTables": len(outcome["actions"]),
                    "cameraTiers": outcome["cameraTiers"],
                    "editedFiles": outcome["editedFiles"],
                }
            )
        )
    elif args.command == "apply":
        print(installer.apply(args.game_root, args.overlay))
    else:
        installer.rollback(args.game_root, args.backup)
        print("rollback verified")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (ValueError, OSError) as e:
        print("combat feel: " + str(e), file=sys.stderr)
        raise SystemExit(2) from e
