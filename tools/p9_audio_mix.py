"""Material sound routing for the open preview mixer. No guessed FMOD project IDs or bank writes."""

import argparse
import xml.etree.ElementTree as ET
from pathlib import Path
from p9_bundle import js


def compile_mix(sound, tier):
    banks = sorted(
        {
            e.get("value")
            for e in ET.parse(sound).findall(".//item")
            if e.get("value", "").lower().endswith(".fev")
        }
    )
    routes = {
        "walk:water": ("Ambience", -9, 110),
        "sprint:water": ("Ambience", -5, 82),
        "heavy:metal": ("Global", -4, 54),
        "break:armor": ("Global", -3, 70),
        "ex:impact": ("Global", -3, 95),
    }
    mapping = {}
    for key, (group, db, delay) in routes.items():
        bank = next(b for b in banks if "/" + group + "/" in b)
        mapping[key] = dict(bank=bank, slot=key, db=db, min_gap_ms=delay)
    return dict(
        banks_checked=len(banks),
        routes=mapping,
        max_voices=12 if tier == "intel-eco" else 40,
        reverb=tier != "intel-eco",
        bgm=dict(ex_duck_db=-7, attack_ms=12, hold_ms=95, release_ms=240),
        event_names_verified=False,
        scope="preview callbacks; requires owner event bindings",
    )


class Mixer:
    def __init__(self, config):
        self.cfg = config
        self.last = {}
        self.active = []
        self.ex = -100000

    def play(self, label, now_ms, length_ms, trigger):
        route = self.cfg["routes"][label]
        self.active = [at for at in self.active if at > now_ms]
        if length_ms <= 0 or now_ms - self.last.get(label, -1000000) < route["min_gap_ms"]:
            return False
        if len(self.active) >= self.cfg["max_voices"]:
            return False
        trigger(route["bank"], route["slot"], 10 ** (route["db"] / 20), self.cfg["reverb"])
        self.last[label] = now_ms
        self.active.append(now_ms + length_ms)
        if label == "ex:impact":
            self.ex = now_ms
        return True

    def gain(self, now_ms):
        p = self.cfg["bgm"]
        dt = now_ms - self.ex
        envelope = max(
            0, min(1, dt / p["attack_ms"], 1 - (dt - p["attack_ms"] - p["hold_ms"]) / p["release_ms"])
        )
        return 10 ** (p["ex_duck_db"] * envelope / 20)


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("sound", type=Path)
    cli.add_argument("out", type=Path)
    cli.add_argument("--tier", choices=["intel-eco", "gpu-max"], required=True)
    a = cli.parse_args()
    a.out.write_bytes(js(compile_mix(a.sound, a.tier)))
