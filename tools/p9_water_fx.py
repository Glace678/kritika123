"""Compile only local supplied effect templates; no stock asset is shipped."""

from pathlib import Path
from xml.etree import ElementTree as ET
import argparse
import copy
from p9_bundle import stage, js


def encoded(root):
    raw = ET.tostring(root, encoding="utf-16", xml_declaration=False)
    ET.fromstring(raw)
    return raw


def compile_fx(root, out):
    template = ET.parse(next(root.rglob("Legendary_WaterRipple_FootPrint_01a.effectInfo")))
    splash = ET.parse(next(root.rglob("BG_WaterSplash_01_01.particleinfo2")))
    changes, bindings = {}, {}
    labels = ["water_step_walk", "water_step_sprint", "water_impact_heavy"]
    for i, label in enumerate(labels):
        obj = copy.deepcopy(template.getroot())
        base = obj.find("EffectData")
        base.find("Length").set("value", str([0.64, 0.88, 1.12][i]))
        for tag in [
            "PolygonEvents",
            "DynamicLightEvents",
            "ScreenEvents",
            "CameraEvents",
            "PostProcessEvents",
        ]:
            base.find(tag)[:] = []
        particles = base.find("ParticleEvents")
        decals = base.find("DecalEvents")
        particles[:] = particles[: 1 + i // 2]
        decals[:] = decals[: min(2, i + 1)]
        if len(decals) > 1:
            decals[1].find("StartTime").set("value", "0.085")
        if i:
            emitter = copy.deepcopy(splash.getroot())
            emitter.find(".//EmitterLifeTime").set("value", str([0, 0.12, 0.22][i]))
            emitter.find(".//Spawn/Amount").set("value", str([0, 2, 6][i]))
            emitter.find(".//Spawn/Interval").set("value", "0.040")
            name = "/Effect/Particle2/" + label + ".particleinfo2"
            changes["AppleMain" + name] = (None, encoded(emitter))
            item = copy.deepcopy(particles[0])
            item.find("Filename").set("value", name)
            particles.append(item)
        path = "/Effect/Script/System/Footprint/" + label + ".effectInfo"
        changes["AppleMain" + path] = (None, encoded(obj))
        bindings[label] = dict(path=path, particles=len(particles), rings=len(decals))
    stage(out, changes)
    (out / "bindings.json").write_bytes(js(bindings))
    return bindings


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("effect_root", type=Path)
    p.add_argument("out", type=Path)
    a = p.parse_args()
    print(compile_fx(a.effect_root, a.out))
