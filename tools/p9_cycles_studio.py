#!/usr/bin/env python3
"""Render actual P9 R2 QA outputs with Blender 4.3 Cycles, CPU-only, no HDRIs or outside assets."""

# Blender --python does not always place this file’s directory on sys.path.
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))

from p9_cycles_scene import Path, argv, camera, colour, init, job, lights, mesh, save, sys
from p9_cycles_water import water
from p9_cycles_rig import native_lod
from p9_cycles_surfaces import effects, sdf
from p9_cycles_motion import film_range, real_pose_film


if job == "physics":
    for n in (22, 15, 41, 64, 81, 109):
        water(n)

if job == "rig":
    native_lod()

if job == "face":
    sdf()

if job == "vfx":
    effects()

if job == "pose-film":
    real_pose_film()

if job == "hydro-film":
    for frame in film_range():
        water(frame)

if job == "bone-ribbon":
    from zenith_bone_ribbon import render
    render(argv[3:], {
        "init": init, "colour": colour, "mesh": mesh,
        "lights": lights, "camera": camera, "save": save,
    })
