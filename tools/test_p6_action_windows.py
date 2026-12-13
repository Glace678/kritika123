#!/usr/bin/env python3
"""Real group-structure tests; authored timings and malformed-file bytes are fixtures."""

from collections import Counter
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
import xml.etree.ElementTree as ET

from combat_feel_overlay import XmlSource, val
from p6_action_windows import command_groups, safe_transitions
from p6_combat_feel_compiler import projectile_graph
from test_p6_assets import xml

RULES = json.loads(
    (Path(__file__).resolve().parents[1] / "config/p6-combat-feel-rules.json").read_text()
)
GROUP_TABLE = """<allm><ActionCommandGroup><ActionGroups>
  <item><NewCommand value="F_WARRIOR_BASIC"/><CommandGroups>
    <item><Command value="Jump"/><NextActionId value="JumpStart"/></item>
    <item><Command value="Dash"/><NextActionId value="FastRun"/></item>
    <item><Command value="Run"/><NextActionId value="Run"/></item>
  </CommandGroups></item>
  <item><NewCommand value="MIXED_BASIC"/><CommandGroups>
    <item><Command value="Dash"/><NextActionId value="FastRun"/></item>
    <item><Command value="Ultimate"/><NextActionId value="Finisher"/>
      <ConditionStatus><item/></ConditionStatus></item>
  </CommandGroups></item>
</ActionGroups></ActionCommandGroup></allm>"""
DEFAULT = '<UseDefaultTimeType value="true"/><ChangeTime value="0.800"/>'
WINDOW = '<StartTime value="0.850"/><EndTime value="0.990"/><ChangeTime value="-1"/>'
STATES = """<States><item><Id value="SetStance"/><StartTime value="-1"/><EndTime value="-1"/><Params>
  <item><key value="StanceType"/><value value="STAND"/></item></Params></item>
  <item><Id value="CreateProjectile"/><StartTime value="0.275"/><EndTime value="-1"/>
  <Params><item><key value="ProjectileId"/><value value="OwnedClipImpact"/></item></Params></item></States>"""
TIMED = """<Effects><item><StartTime value="0.320"/><EndTime value="0.56"/></item></Effects>
<Sounds><item><StartTime value="0.40"/><Duration value="0.1"/></item></Sounds>
<Buffs><item><StartTime value="0.2"/><Duration value="0.20"/></item></Buffs>"""


def action(default, end, group="F_WARRIOR_BASIC", extra="", states=STATES, timed=TIMED):
    def clip(a):
        return (
            '<item><Id value="' + a + '"/><PlayTime value="1.00"/>' + states + timed + extra + "</item>"
        )

    def row(a, s):
        return (
            '<item><Id value="' + a + '"/><LinkedActions><item><Command value="' + group + '"/>'
            '<UseGroupCommandType value="true"/>' + s + "</item></LinkedActions></item>"
        )

    raw = (
        "<allm><Actions>"
        + clip("assured_light")
        + clip("assured_heavy")
        + "</Actions><ActionCommands>"
        + row("assured_light", default)
        + row("assured_heavy", end)
        + "</ActionCommands></allm>"
    )
    return xml(raw)


def exact_bad_projectiles(root):
    d = root / "NpcProjectile/BossNPC"
    d.mkdir(parents=True, exist_ok=True)
    (d / "Rg09_DianaProjectile.xml").write_bytes(b'<?xml version="1.0" encoding="utf-16"?><allm/>')
    (d / "RgRd05_InQBossProjectile.xml").write_text(
        "<allm>\n" + "\n" * 1334 + "<bad>&unknown value</bad>\n</allm>"
    )


class ActionCases(unittest.TestCase):
    def run_windows(self, raw, durations=None):
        doc = XmlSource(raw, True)
        groups = command_groups(ET.fromstring(GROUP_TABLE))
        self.assertEqual(len(groups["F_WARRIOR_BASIC"]), 3)
        self.assertFalse(groups["MIXED_BASIC"])
        edits, skips = safe_transitions(
            doc,
            {"assured_light", "assured_heavy"},
            {"assured_light": "Light", "assured_heavy": "Heavy"},
            RULES,
            groups,
            durations
            if durations is not None
            else {"OwnedClipImpact": __import__("decimal").Decimal(".125")},
        )
        return edits, skips, doc.finish()

    def test_two_authored_shapes_preserve_unrelated_values(self):
        raw = action(DEFAULT, WINDOW)
        edits, skips, out = self.run_windows(raw)
        self.assertFalse(skips)
        self.assertEqual(
            [(x["field"], x["old_ms"], x["new_ms"], x["tail_ms"]) for x in edits],
            [("ChangeTime", 800, 765, 560), ("StartTime", 850, 820, 560)],
        )
        self.assertEqual(
            out,
            raw.replace('value="0.800"'.encode("utf-16le"), 'value="0.765"'.encode("utf-16le")).replace(
                'value="0.850"'.encode("utf-16le"), 'value="0.82"'.encode("utf-16le")
            ),
        )
        if os.environ.get("P6_ACTION_TEST_RECEIPT"):
            Path(os.environ["P6_ACTION_TEST_RECEIPT"]).write_text(
                json.dumps(
                    {
                        "authored_fixture": True,
                        "window_edits": edits,
                        "exact_only_numeric_value_bytes_changed": True,
                    }
                )
                + "\n"
            )

    def test_reject_forced_motion_mixed_group_and_unknown_tails(self):
        candidates = [
            (action(DEFAULT, WINDOW, group="MIXED_BASIC"), None, "mixed_or_unknown_group"),
            (
                action(
                    DEFAULT,
                    WINDOW,
                    extra='<AnimationDrivenMoving><HorizontalMove value="true"/></AnimationDrivenMoving>',
                ),
                None,
                "forced_animation_movement",
            ),
            (
                action(DEFAULT, WINDOW, timed=TIMED + "<EffectsByClass><item/></EffectsByClass>"),
                None,
                "EffectsByClass_unbounded",
            ),
            (
                action(DEFAULT, WINDOW, timed=TIMED.replace('value="0.56"', 'value="NaN"')),
                None,
                "Effects_invalid_time",
            ),
            (action(DEFAULT, WINDOW), {}, "projectile_lifetime_unproven"),
            (
                action(DEFAULT, WINDOW, timed=TIMED.replace('value="0.56"', 'value="0.83"')),
                None,
                "gameplay_tail_guard",
            ),
            (
                action(DEFAULT.replace("0.800", "-1"), WINDOW.replace("0.990", "0.820")),
                None,
                "native_sentinel_or_range",
            ),
        ]
        for raw, life, reason in candidates:
            with self.subTest(reason=reason):
                edits, skips, out = self.run_windows(raw, life)
                self.assertEqual(edits, [])
                self.assertIn(reason, skips)
                self.assertEqual(out, raw)

    def test_malformed_files_individually_and_sqlite_priority(self):
        with tempfile.TemporaryDirectory() as t:
            w = Path(t)
            db = w / "fixture.db"
            p = w / "Projectile"
            con = sqlite3.connect(db)
            with con:
                con.execute("""CREATE TABLE Projectile (Id, SkillIds, Duration, TimeToLive, ActionListId, DestroyActionId,
                   ProjectileActionsWhenHit_ActionId, ProjectileOverrideInfoOnPvp_Duration,
                   ProjectileOverrideInfoOnPvp_TimeToLive, CollideWithProjectileInfo_CallbackScript)""")
                con.execute(
                    "INSERT INTO Projectile(Id,SkillIds,Duration,TimeToLive) VALUES('keep','FromSqlite',0.1,0.2)"
                )
                con.execute(
                    "CREATE TABLE SuperArmorCrashOverrideInfo (SkillId, SkillLevelRange, SuperArmorCrash)"
                )
                con.execute(
                    "INSERT INTO SuperArmorCrashOverrideInfo VALUES('FromSqlite','(-1,-1)','true')"
                )
            con.close()
            exact_bad_projectiles(p)
            good = """<allm><row><item type='Apple::Sdb::Projectile'>
              <Id value='keep'/><SkillIds><item value='WrongLoose'/></SkillIds>
            </item><item type='Apple::Sdb::Projectile'>
              <Id value='extra'/><SkillIds><item value='FromLoose'/></SkillIds>
              <Duration value='0.5'/><TimeToLive value='0.6'/>
            </item></row></allm>"""
            (p / "normal.xml").write_text(good)
            ids, crash, times, skip, n = projectile_graph(db, p)
            self.assertEqual(ids["keep"], {"FromSqlite"})
            self.assertEqual(ids["extra"], {"FromLoose"})
            self.assertEqual(crash, {"FromSqlite"})
            self.assertEqual(n, 1)
            self.assertEqual(len(skip), 2)
            self.assertTrue(all(row["error_type"] == "ExpatError" for row in skip))
            self.assertTrue(any(row["line"] == 1336 for row in skip))
            self.assertTrue(all("NpcProjectile/BossNPC/" in row["file"] for row in skip))
            self.assertGreater(times["extra"], times["keep"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
