#!/bin/sh
set -eu
cd "$1"
ffmpeg -nostdin -loglevel error -y -framerate 1 -i water_%02d.png -vf 'tile=3x2:padding=6:margin=6:color=0x101b28' -frames:v 1 water_ripple_physics_showcase.png
ffmpeg -nostdin -loglevel error -y -framerate 1 -i cloth_%02d.png -vf 'tile=3x1:padding=6:margin=6:color=0x101b28' -frames:v 1 cloth_dynamics_showcase.png
ffmpeg -nostdin -loglevel error -y -framerate 1 -i weather_%02d.png -vf 'tile=2x2:padding=6:margin=6:color=0x101b28' -frames:v 1 weather_atmosphere_showcase.png
