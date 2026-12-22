"""Exercise the production Windows spatial PCM entry and verify emitted samples, not just geometry metadata.
Use project Python with NumPy: python tools/win22_acoustic_witness.py NATIVE_BUILD EMPTY_OUTPUT.
No system audio or original samples involved. The WAVs are independent synthetic 48 kHz fixtures.
"""
import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
from common.p18_acoustic_lab import Native, SR, teaching, wav_bytes


def spectrum(samples):
    mono = np.mean(samples, axis=1)
    window = np.hanning(len(mono))
    coeff = np.abs(np.fft.rfft(mono * window))
    return [float(coeff[round(hz * len(mono)/SR)]) for hz in (80,900,6000)]


def render(build, output):
    dll = build / "audio.dll"
    stamp = json.loads((build/"native-build.json").read_text(encoding="utf8"))
    native = Native(dll, stamp["sha256"][dll.name])
    output.mkdir(parents=True, exist_ok=False)
    cases = {}
    for case in ("open","stone","wood","water","metal","corner","clear","reflection"):
        samples, record = native.render(teaching(), case)
        if not np.isfinite(samples).all() or not np.any(samples):
            raise ValueError(f"{case} generated invalid PCM")
        wave = wav_bytes(samples)
        (output / (case+".wav")).write_bytes(wave)
        cases[case] = dict(geometry=record["geometry"],haptic_events=len(record["haptics"]),
                           bands=spectrum(samples), sha256=hashlib.sha256(wave).hexdigest())
    open_bands=cases["open"]["bands"]
    for rec in cases.values():
        rec["band_to_open"]=[s/o for s,o in zip(rec["bands"],open_bands)]
    if not (cases["open"]["geometry"]["blocked"]==0 and cases["stone"]["geometry"]["blocked"]>0):
        raise ValueError("occlusion does not distinguish stone from an empty scene")
    wall=cases["stone"]["band_to_open"]
    if not (0 < wall[2] < wall[1] < wall[0] < 1):
        raise ValueError("decoded response did not attenuate bands in physical order")
    if not (cases["corner"]["geometry"]["blocked"] > cases["clear"]["geometry"]["blocked"]):
        raise ValueError("corner and clear rays not distinguished")
    if cases["reflection"]["geometry"]["echo_gain"]<=0:
        raise ValueError("reflection case did not return an image-source echo")
    if len({x["sha256"] for x in cases.values()})<6:
        raise ValueError("render cases are unexpectedly identical")
    receipt=dict(dll_sha256=stamp["sha256"][dll.name], frames=len(teaching()), sampling_hz=SR,
                 channels=2, boundary="software WAV, not physical speakers or actuators", cases=cases)
    (output/"spatial.json").write_text(json.dumps(receipt,indent=2),encoding="utf8")
    print({k:(v["geometry"]["blocked"],v["band_to_open"]) for k,v in cases.items()})


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("build",type=Path)
    cli.add_argument("output",type=Path)
    args=cli.parse_args()
    render(args.build,args.output)
