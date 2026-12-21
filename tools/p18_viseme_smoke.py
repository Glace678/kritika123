"""【模块职责】比较三条公开授权人声元音与自有十二槽时间夹具，并在真实浏览器以原声时钟驱动口型。
【上下游】独立元音来源、原表摘要、沙箱浏览器与新目录；不把授权测量样本当原游戏配音。
【不变量】原声测量前后摘要相同；参考元音不带音素提示，另一个纯测试音只证明手工时间轴功能。
【修改指南】须保留识别不符和缺乏原版映射的记录；不能把几段单元音外推到三语全部台词。
"""

import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import struct
import subprocess
import sys
from time import monotonic
from types import SimpleNamespace
import wave
import numpy as np
from playwright.sync_api import sync_playwright
from common.p18_viseme_bake import bake
from common.p18_viseme_codec import lookup, SHAPES

ROOT = Path(__file__).resolve().parents[1]


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def inputs(public, out):
    source = json.loads((public / "SOURCE.json").read_text())
    clips = []
    for key in ("i", "u", "a"):
        orig = public / (key + ".ogg")
        data = orig.read_bytes()
        (out / (key + ".ogg")).write_bytes(data)
        assert sha(orig) == source[key]["sha256"]
        clips.append({"id": "reference-" + key, "file": key + ".ogg", "sha256": sha(orig)})
    study = out / "alignment.wav"
    x = np.arange(23040) / 16000
    tone = (3500 * np.sin(2 * np.pi * 180 * x) + 350 * np.sin(2 * np.pi * 920 * x)).astype("<i2")
    with wave.open(str(study), "wb") as w:
        w.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        w.writeframes(tone.tobytes())
    phones = ("sil", "m", "f", "θ", "t", "s", "ʃ", "a", "e", "i", "o", "u")
    hints = [{"start_ms": i * 120, "end_ms": (i + 1) * 120, "ipa": ph} for i, ph in enumerate(phones)]
    clips.append({"id": "alignment-12", "file": study.name, "sha256": sha(study), "phones": hints})
    p = out / "selected.json"
    p.write_text(json.dumps({"schema": "p18-authorized-voices-1", "clips": clips}, ensure_ascii=False) + "\n")
    return p, clips


@contextmanager
def workshop(args, pack, voice, hashes):
    script = ROOT / "model_viewer_upgrade" / "p9_workshop.py"
    env = dict(os.environ, PYTHONPATH=str(ROOT) + os.pathsep + str(script.parent))
    cmd = [
        sys.executable,
        "-u",
        str(script),
        "--port",
        "0",
        "--p18-viseme-preview",
        str(pack),
        hashes[0],
        "reference-a",
        str(voice),
        hashes[1],
    ]
    p = subprocess.Popen(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        for line in p.stdout:
            match = re.search(r"Open (http://127[.]0[.]0[.]1:[0-9]+)", line)
            if match:
                break
        else:
            raise ValueError("local viseme workshop did not open")
        yield match.group(1)
    finally:
        p.send_signal(signal.SIGINT)
        try:
            p.wait(timeout=2)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()


def observe(page, origin, png):
    page.set_default_timeout(3400)
    page.route("**/*", lambda r: r.continue_() if r.request.url.startswith(origin + "/") else r.abort())
    page.goto(origin + "/zenith")
    page.locator('a[href="/zenith/visemes/"]').click()
    page.locator("#seek:not([disabled])").wait_for()
    face = page.locator("#face")
    duration = int(face.get_attribute("data-duration-ms"))
    page.locator("#start").click()
    page.locator('#face[data-speaking="true"]').wait_for()
    ms = int(face.get_attribute("data-audio-ms"))
    kind = face.get_attribute("data-shape")
    assert 0 <= ms < duration and kind != "REST"
    face.screenshot(path=str(png))
    page.locator("#pause").click()
    page.locator('#face[data-playing="false"][data-shape="REST"]').wait_for()
    seek = page.locator("#seek")
    seek.focus()
    seek.press("Home")
    seek.press("ArrowRight")
    seek.press("ArrowRight")
    page.wait_for_function(
        "(t) => Math.abs(Number(document.querySelector('#face').dataset.audioMs)-t) < 25",
        arg=duration / 2,
    )
    half = int(face.get_attribute("data-audio-ms"))
    assert abs(half - duration / 2) < 25
    page.locator("#continue").click()
    page.locator('#face[data-speaking="true"]').wait_for()
    page.locator('#face[data-playing="false"][data-shape="REST"]').wait_for()
    page.wait_for_function("() => document.querySelector('#voice').ended")
    # Media engines can finish an Ogg before its advertised final granule; keep the observed error.
    end = int(face.get_attribute("data-audio-ms"))
    return {
        "browser_duration_ms": duration,
        "observed_play_ms": ms,
        "observed_shape": kind,
        "seek_half_ms": half,
        "observed_end_ms": end,
        "end_difference_from_metadata_ms": end - duration,
        "actual_native_media_ended": True,
        "pause_and_end_rest": True,
        "canvas_sha256": sha(png),
    }


def browser(args, pack, voice):
    with workshop(args, pack, voice, [sha(pack), sha(voice)]) as origin, sync_playwright() as pw:
        b = pw.chromium.launch(
            executable_path=str(args.chromium),
            chromium_sandbox=True,
            headless=True,
            args=["--disable-background-networking", "--disable-component-update", "--use-angle=swiftshader"],
        )
        try:
            return dict(
                observe(b.new_page(viewport={"width": 880, "height": 740}), origin, args.output / "face.png"),
                browser=b.version,
            )
        finally:
            b.close()


def independent_cases(manifest, clips, result, pack):
    outcomes = {}
    for item in result["clip_details"][:3]:
        key = item["id"]
        label = {"reference-a": "A", "reference-i": "I", "reference-u": "U"}[key]
        usable = {k: n for k, n in item["acoustic_shape_frames"].items() if k != "REST"}
        got = max(usable, key=usable.get)
        assert usable[got] > 0 and item["provided_alignment_frames"] == 0
        outcomes[key] = {
            "labeled": label,
            "dominant": got,
            "match": label == got,
            "median_f1_f2_hz": item["median_f1_f2_hz"],
        }
    sample = lookup(pack, "alignment-12")
    segment = sample["cues"][:12]
    assert [q[:2] for q in segment] == [[12 * i, i] for i in range(12)] and all(q[2] >= 14 for q in segment)
    assert result["native_expression"]["loose_audio_named_in_this_archive"] == 0
    assert result["native_expression"]["native_viseme_slot_mapping"] is None
    assert len(result["native_expression"]["native_rows"]) == 9
    for input in clips:
        assert sha(manifest.parent / input["file"]) == input["sha256"]
    return outcomes


def finish(result, outcomes, web, pack, args, start):
    original = result["native_expression"]
    diff = abs(web["browser_duration_ms"] - result["clip_details"][2]["samples_16k"] / 16)
    summary = {
        "scope": "Three public vowels plus a timing fixture; no original game voices.",
        "source_audio_unchanged": True,
        "actual_audio_files": 4,
        "untimed_labeled_vowel_results": outcomes,
        "labeled_matches": sum(v["match"] for v in outcomes.values()),
        "manual_fixture_all_12_shapes": True,
        "registered_native_actions": len(original["native_rows"]),
        "native_source_bytes": original["table_bytes"],
        "native_expression_sha256": original["table_sha256"],
        "original_loose_voices_in_small_archive": 0,
        "original_shape_mapping": None,
        "index_bytes": pack.stat().st_size,
        "index_sha256": sha(pack),
        "runs": result["total_runs"],
        "samples_16k": result["audio_samples_16k"],
        "clip_durations_and_hashes": [
            [x["id"], x["samples_16k"] / 16, x["sha256"]] for x in result["clip_details"]
        ],
        "time_quantum_ms": 10,
        "gpu_or_physical_audio_measured": False,
        "browser_pcm_duration_difference_ms": round(diff, 3),
        "web": web,
        "smoke_seconds": round(monotonic() - start, 3),
    }
    with args.evidence.open("x") as out:
        out.write(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary))


def main():
    ap = argparse.ArgumentParser()
    for k in ("archive", "public-fixtures", "output", "evidence", "chromium"):
        ap.add_argument("--" + k, required=True, type=Path)
    ap.add_argument("--expect-archive-sha256", required=True)
    args = ap.parse_args()
    start = monotonic()
    args.output.mkdir()
    manifest, clips = inputs(args.public_fixtures, args.output)
    dst = args.output / "index"
    opt = SimpleNamespace(
        archive=args.archive,
        expect_archive_sha256=args.expect_archive_sha256,
        manifest=manifest,
        expect_manifest_sha256=sha(manifest),
        output=dst,
    )
    result = bake(opt)
    pack = dst / "lips.vsync"
    outcomes = independent_cases(manifest, clips, result, pack)
    web = browser(args, pack, args.output / "a.ogg")
    finish(result, outcomes, web, pack, args, start)


if __name__ == "__main__":
    main()
