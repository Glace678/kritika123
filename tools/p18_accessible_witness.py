"""【职责】实际软件 Vulkan 单帧回读，与独立双精度 Oklab/时域标准参考比对；仅导出静止的图示。"""

import argparse, hashlib, json, tempfile
from pathlib import Path
import numpy as np
from PIL import Image, ImageDraw
from common.p18_accessible_colour import (
    VISION,
    LUMA,
    lab,
    perceived,
    contrast,
    corrected,
    protected,
)
from common.p18_accessible_render import pass_frame, pixels
from common.p18_accessible_diagram import source
from common.p18_flash_meter import FlashAreaMeter


def optical_record(scene, tag, spots, gpu, m, label):
    want = corrected(scene[..., :3], tag, m, 1)
    error = float(np.max(abs(gpu[..., :3] - want)))
    assert error < 0.00006, (label, error)
    h0, s0 = (scene[y, x, :3] for y, x in spots)
    h1, s1 = (gpu[y, x, :3] for y, x in spots)
    orig = perceived(h0, m), perceived(s0, m)
    new = perceived(h1, m), perceived(s1, m)
    sep = lambda p: float(np.linalg.norm(lab(p[0]) - lab(p[1])))
    record = dict(
        mode=label,
        all_pixel_reference_max=error,
        base_delta_oklab=sep(orig),
        corrected_delta_oklab=sep(new),
        base_luma_ratio=contrast(*orig),
        corrected_luma_ratio=contrast(*new),
        points=spots,
        alpha_max_error=float(np.max(abs(gpu[..., 3] - scene[..., 3]))),
    )
    glyph_contrast = []
    for role, field in enumerate(new, 1):
        y, x = np.argwhere((tag[..., 1] == role) & (tag[..., 2] > 0.9))[0]
        glyph_contrast.append(contrast(perceived(gpu[y, x, :3], m), field))
    record["actual_glyph_to_field_contrast"] = glyph_contrast
    if m:
        assert min(glyph_contrast) >= 4.5
    return record


def optical(files, o, tmp):
    scene, tag, spots = source()
    h, w = scene.shape[:2]
    big = Image.new("RGB", (w * 2, (h + 23) * 2), (20, 32, 40))
    dr = ImageDraw.Draw(big)
    rows = []
    dev = ""
    red = lab([1, 0, 0])
    assert np.max(abs(red - [0.62795536, 0.22486306, 0.12584630])) < 1e-7
    for m, label in enumerate(VISION):
        gpu, dev = pass_frame(
            files, scene, tag, scene, m, 1, False, 1 / 60, 0.36, tmp, "diagram" + str(m)
        )
        rows.append(optical_record(scene, tag, spots, gpu, m, label))
        pos = (m % 2 * w, m // 2 * (h + 23))
        big.paste(Image.fromarray(pixels(gpu)).convert("RGB"), pos)
        dr.text(
            (pos[0] + 4, pos[1] + h + 3),
            label.upper() + " / ! = danger, tick = safe",
            fill=(225, 235, 228),
        )
        if m:
            assert (
                rows[-1]["corrected_delta_oklab"] > rows[-1]["base_delta_oklab"]
                and rows[-1]["corrected_luma_ratio"] > 2
            )
    big.save(o / "static-accessibility.png")
    return rows, dev


def meter(seq, fps):
    m = FlashAreaMeter()
    for i, c in enumerate(seq):
        m.update(np.broadcast_to(c, (18, 32, 3)), i / fps)
    return m.summary()


def signal_rows(fps):
    times = np.arange(2 * fps) / fps
    scene = []
    prev = []
    reference = []
    samples = []
    for freq, col in (
        (4.0, [0.90, 0.90, 0.90]),
        (8.0, [0.88, 0.14, 0.13]),
        (12.0, [0.78, 0.83, 0.88]),
    ):
        low = np.array([0.14, 0.16, 0.18])
        high = np.array(col)
        q = np.where((np.sin(2 * np.pi * times * freq) > 0.02)[:, None], high, low)
        last = np.full(3, 0.18)
        past = []
        out = []
        for v in q:
            past.append(last.copy())
            last = protected(v, last, 1 / fps)
            out.append(last.copy())
        scene.append(q)
        prev.append(past)
        reference.append(out)
        samples.append(dict(frequency_hz=freq, source=meter(q, fps)))
    raw = np.array(scene)
    old = np.array(prev)
    ref = np.array(reference)
    return times, raw, old, ref, samples


def numeric(files, fps, tmp):
    times, raw, old, ref, samples = signal_rows(fps)
    rgba = np.ones((*raw.shape[:2], 4))
    rgba[..., :3] = raw
    history = np.ones_like(rgba)
    history[..., :3] = old
    tags = np.zeros_like(rgba)
    gpu, _ = pass_frame(
        files, rgba, tags, history, 0, 0, True, 1 / fps, 0.36, tmp, "numbers" + str(fps)
    )
    error = float(np.max(abs(gpu[..., :3] - ref)))
    assert error < 0.00001
    for i, seq in enumerate(gpu[..., :3]):
        stats = meter(seq, fps)
        assert (
            stats["broad_luminance_pairs_per_s"] == 0
            and stats["broad_red_proxy_pairs_per_s"] == 0
        )
        y = seq @ LUMA
        rates = np.abs(np.diff(np.r_[0.18, y])) * fps
        r = np.max(abs(seq - old[i])) * fps
        samples[i].update(
            filtered=stats,
            max_luminance_rate=float(rates.max()),
            max_channel_rate=float(r),
        )
        assert rates.max() < 0.3601 and r < 0.3601
    return dict(
        fps=fps,
        numerical_rows=raw.shape[0],
        frame_count_each=len(times),
        gpu_cpu_max_error=error,
        signals=samples,
    )


def chained(files, tmp):
    scene, tag, _ = source(32, 24)
    history = np.full_like(scene, 0.18)
    errors = []
    moves = []
    for i in range(4):
        expected = protected(scene[..., :3], history[..., :3], 1 / 60)
        frame, _ = pass_frame(
            files, scene, tag, history, 0, 0, True, 1 / 60, 0.36, tmp, "chain" + str(i)
        )
        errors.append(float(np.max(abs(frame[..., :3] - expected))))
        moves.append(float(np.max(abs(frame[..., :3] - history[..., :3]))))
        history = frame
    assert max(errors) < 1e-5 and max(moves) < 0.006001
    return dict(
        steps=4,
        history="actual previous GPU RGBA32F",
        worst_cpu_reference=max(errors),
        max_step=max(moves),
    )


def main(a):
    o = a.out
    o.mkdir(exist_ok=True, parents=True)
    files = {
        k: getattr(a, k).resolve() for k in ("runner", "vertex", "fragment", "icd")
    }
    with tempfile.TemporaryDirectory(prefix="p18-numeric-only-") as t:
        tmp = Path(t)
        rows, dev = optical(files, o, tmp)
        nums = [numeric(files, f, tmp) for f in (30, 60, 120)]
        chain = chained(files, tmp)
    report = dict(
        software_vulkan_device=dev,
        static_perception=rows,
        numerical_only_history_atlas=nums,
        four_real_sequential_passes=chain,
        screenshot_sha256=hashlib.sha256(
            (o / "static-accessibility.png").read_bytes()
        ).hexdigest(),
        physical_device_runs=0,
        medical_or_broadcast_certification=False,
        unfiltered_flash_video_produced=False,
    )
    (o / "native-proof.json").write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    for k in ("runner", "vertex", "fragment", "icd", "out"):
        p.add_argument("--" + k, type=Path, required=True)
    main(p.parse_args())
