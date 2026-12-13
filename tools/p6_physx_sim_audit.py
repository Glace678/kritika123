#!/usr/bin/env python3
"""Calibrate a fixed-step model, not a measurement of PhysX/D3D/driver behavior."""

import argparse
from fractions import Fraction
import json
import math
from pathlib import Path
import xml.etree.ElementTree as ET

RENDERS = (60, 120, 144, 165, 240)
STEPS = (60, 90, 120)
ITERS = (8, 10, 12, 16)
CACHE = (
    "AnimationFormatCacheMemory",
    "SharedTextureCacheMemory",
    "SharedEffectTextureCacheMemory",
    "SharedMapObjectTextureCacheMemory",
)
ROOT = Path(__file__).resolve().parents[1]


def simulate(hz, physics, iterations, spike_ms, duration=2, thickness=0.20, speed=20.0):
    """Frictional knockback and gravity use semi-implicit Euler; collision test is discrete.
    Each projection removes 1/2 penetration. The iteration proxy has no hardware time unit.
    """
    fixed = Fraction(1, physics)
    remain = Fraction(duration)
    accumulator = Fraction()
    dt = float(fixed)
    frames = ticks = max_ticks = 0
    x = y = 0.0
    vx, vy = speed, 12.0
    peak = 0.0
    while remain:
        # Every 23rd render interval injects a declared stall; final interval clipped to exact duration.
        frame = min(remain, Fraction(1, hz) + (Fraction(spike_ms, 1000) if frames % 23 == 17 else 0))
        remain -= frame
        accumulator += frame
        count, accumulator = divmod(accumulator, fixed)
        max_ticks = max(max_ticks, count)
        for _ in range(count):
            vy -= 9.81 * dt
            y += vy * dt
            x += vx * dt
            vx *= math.exp(-2.0 * dt)
            peak = max(peak, y)
        frames += 1
        ticks += count
    assert accumulator == 0 and ticks == physics * duration
    max_move = speed * dt
    return dict(
        render_hz=hz,
        physics_hz=physics,
        iterations=iterations,
        spike_ms=spike_ms,
        frames=frames,
        ticks=ticks,
        max_substeps_in_frame=max_ticks,
        integration_dx_bound_m=max_move,
        discrete_barrier_speed_limit_mps=thickness / dt,
        estimated_projection_residual_m=max_move * (0.5**iterations),
        solver_units_peak_frame=max_ticks * iterations,
        solver_units_total=ticks * iterations,
        gravity_final_m=y,
        gravity_error_m=y - (12 * duration - 0.5 * 9.81 * duration**2),
        apex_m=peak,
        knockback_m=x,
        knockback_error_m=x - speed / 2 * (1 - math.exp(-2 * duration)),
    )


def verify_profiles(root=ROOT):
    catalog = json.loads((root / "docs/ENGINE_CONFIG_CATALOG.json").read_text(encoding="utf-8"))
    registered = {(row["section"].casefold(), row["key"].casefold()) for row in catalog["registrations"]}
    registered.update(
        (row["section"].casefold(), row["key"].casefold())
        for row in catalog["nonregistrar_reader_evidence"]
    )
    from_catalog = {key for sec, key in registered if sec == "physx"}
    result = {}
    for path in sorted((root / "kritika_test/profiles/p6").glob("*.xml")):
        node = ET.parse(path).getroot()
        assert node.get("name") == path.stem
        system = node.find("System")
        for sec in system:
            for key in sec:
                assert (sec.tag.casefold(), key.tag.casefold()) in registered, (sec.tag, key.tag)
        phys = {n.tag: n.get("value") for n in system.find("Physx")}
        assert {k.casefold() for k in phys} <= from_catalog and int(phys["timestepinverse"]) in STEPS
        assert int(phys["interation"]) in ITERS and phys["enablevisualization"] == "false"
        assert phys["loadstaticobject"] == "true"
        cache = {n.tag: int(n.get("value")) for n in system.find("Cache")}
        assert set(cache) == set(CACHE)
        total = sum(cache.values()) // (1 << 20)
        assert total <= 256 and all(16 << 20 <= v <= 128 << 20 for v in cache.values())
        result[path.stem] = dict(
            physics_hz=int(phys["timestepinverse"]),
            iterations=int(phys["interation"]),
            cache_MiB=total,
            unassigned_until_warning_MiB=3584 - total,
        )
    assert len(result) == 4
    return result


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", type=Path)
    args = ap.parse_args()

    def simulation_sweep():
        result = []
        for h in RENDERS:
            for t in STEPS:
                for i in ITERS:
                    for s in (0, 16, 33, 50):
                        result.append(simulate(h, t, i, s))
        return result

    data = simulation_sweep()
    for t in STEPS:
        same = {
            (r["ticks"], r["gravity_final_m"], r["knockback_m"]) for r in data if r["physics_hz"] == t
        }
        assert len(same) == 1
    result = dict(
        model_only=True,
        assumes_fixed_accumulator=True,
        runtime_step_units_verified=False,
        windows_measured=False,
        thickness_m=0.20,
        initial_speed_mps=20.0,
        duration_s=2,
        rows=data,
        profiles=verify_profiles(),
    )
    text = json.dumps(result, indent=2, sort_keys=True) + "\n"
    if args.out:
        args.out.write_text(text, encoding="utf-8")
    else:
        print(text, end="")


if __name__ == "__main__":
    main()
