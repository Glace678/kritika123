"""【职责】验证本机声学 DLL 的遮挡、绕射、反射与实际分频输出。
【上下游】已编译的自有 Windows DLL 与自有校准素材，输出本地测量。
【不变量】不读玩家存档，不将纯软件测试当成游戏或实体硬件验收。
【复核】给定同一构建摘要，重新运行本文件所列的原生 API 和独立解码器。
"""

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
from common.p18_acoustic_lab import Native, SR, positions, teaching, wall, wav_bytes


def spectrum(samples):
    mono = np.mean(samples, axis=1)
    window = np.hanning(len(mono))
    coeff = np.abs(np.fft.rfft(mono * window))
    return [float(coeff[round(hz * len(mono) / SR)]) for hz in (80, 900, 6000)]


def reject_collinear_edit(native):
    try:
        native.geometry([(0, 0, 0), (1, 0, 0), (2, 0, 0)], [(0, 1, 2, 0, 1)])
    except ValueError as error:
        if str(error) != "native indexed scene rejected":
            raise
        return
    raise ValueError("collinear editor face unexpectedly accepted")


def room_edit_reference(native, rejected_edit):
    if not native.start(1, SR):
        raise ValueError("ordinary isolated mono start failed")
    try:
        native.geometry(*wall("stone"))
        native.scene(*positions("stone"))
        if not native.strength(0.75):
            raise ValueError("acoustic intensity rejected")
        # Calibration pulses carry a filter/echo tail across the editor's room update.
        pulse = np.zeros(1920, dtype="f4")
        pulse[::113] = 0.32
        native.blocks(pulse)
        previous = native.facts()
        if rejected_edit:
            reject_collinear_edit(native)
        if native.facts() != previous:
            raise ValueError("rejected room edit modified the active physical scene")
        tail, events = native.blocks(np.zeros(1920, dtype="f4"))
        finished = native.facts()
        native.geometry(*wall("open"))
        replacement = native.scene(*positions("open"))
        if not previous["blocked"] or replacement["blocked"] or replacement["haptic_frame"]:
            raise ValueError("valid room replacement failed to start a fresh open room")
        return tail, events, finished
    finally:
        native.stop()


def check_room_edit(native):
    control, events, facts = room_edit_reference(native, False)
    revised, other_events, other_facts = room_edit_reference(native, True)
    if not np.any(control) or not np.array_equal(control, revised):
        raise ValueError("rejected room edit changed the continuing PCM tail")
    if other_events != events or other_facts != facts:
        raise ValueError("rejected room edit changed haptics or the physical room")
    return {"frames": len(control), "channels": 2, "identical_haptic_events": len(events),
            "tail_sha256": hashlib.sha256(control.tobytes()).hexdigest()}


def render(build, output):
    dll = build / "audio.dll"
    stamp = json.loads((build / "native-build.json").read_text(encoding="utf8"))
    native = Native(dll, stamp["sha256"][dll.name])
    output.mkdir(parents=True, exist_ok=False)
    cases = {}
    for case in ("open", "stone", "wood", "water", "metal", "corner", "clear", "reflection"):
        samples, record = native.render(teaching(), case)
        if not np.isfinite(samples).all() or not np.any(samples):
            raise ValueError(f"{case} generated invalid PCM")
        wave = wav_bytes(samples)
        (output / (case + ".wav")).write_bytes(wave)
        cases[case] = dict(
            geometry=record["geometry"],
            haptic_events=len(record["haptics"]),
            bands=spectrum(samples),
            sha256=hashlib.sha256(wave).hexdigest(),
        )
    open_bands = cases["open"]["bands"]
    for rec in cases.values():
        rec["band_to_open"] = [s / o for s, o in zip(rec["bands"], open_bands)]
    if not (cases["open"]["geometry"]["blocked"] == 0 and cases["stone"]["geometry"]["blocked"] > 0):
        raise ValueError("occlusion does not distinguish stone from an empty scene")
    wall = cases["stone"]["band_to_open"]
    if not (0 < wall[2] < wall[1] < wall[0] < 1):
        raise ValueError("decoded response did not attenuate bands in physical order")
    if not (cases["corner"]["geometry"]["blocked"] > cases["clear"]["geometry"]["blocked"]):
        raise ValueError("corner and clear rays not distinguished")
    if cases["reflection"]["geometry"]["echo_gain"] <= 0:
        raise ValueError("reflection case did not return an image-source echo")
    if len({x["sha256"] for x in cases.values()}) < 6:
        raise ValueError("render cases are unexpectedly identical")
    receipt = dict(
        dll_sha256=stamp["sha256"][dll.name],
        frames=len(teaching()),
        sampling_hz=SR,
        channels=2,
        boundary="software WAV, not physical speakers or actuators",
        cases=cases,
        rejected_edit_preserves_live_room=check_room_edit(native),
    )
    (output / "spatial.json").write_text(json.dumps(receipt, indent=2), encoding="utf8")
    print({k: (v["geometry"]["blocked"], v["band_to_open"]) for k, v in cases.items()})


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("build", type=Path)
    cli.add_argument("output", type=Path)
    args = cli.parse_args()
    render(args.build, args.output)
