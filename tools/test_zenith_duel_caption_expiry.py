"""【模块职责】用真实本机Native相机/字幕校验离线回放活跃打击归属。
【输入输出】自造顺序双席HP差与真实普通C ABI相机，输出实际原生几何、字形摘要与过期负对照。
【不变量】完整打击收据不丢；已经过期的同序号字形不能再被解释为当前真实命中。
【修改指南】本例是自有视觉组件，不声称原版战斗或在线人物实测。
"""
import ctypes
from contextlib import nullcontext
from hashlib import sha256
import json
import os
from pathlib import Path
import sys

import zenith_duel_caption_view as view
from zenith_physics_hud import DuelHud


def snapshots(count):
    hp = [10000, 10000]
    score = 0
    rows = []
    for tick in range(1, count + 1):
        events = [0, 0]
        if (tick - 2) % 15 == 0:
            seat = ((tick - 2) // 15) % 2
            hp[seat] -= 7
            events[1 - seat] = 8
            score += 1
        actors = [
            dict(position=[-1.0, 0.0, 0.0], fields=dict(hp=hp[0], event=events[0])),
            dict(position=[1.0, 0.0, 0.0], fields=dict(hp=hp[1], event=events[1])),
        ]
        frame = dict(tick=tick, counts=dict(scores=score), actors=actors)
        digest = sha256(json.dumps(frame, sort_keys=True).encode()).hexdigest()
        rows.append((frame, digest))
    return rows


def geometry():
    return dict(
        origin=[0., 0., 0.], positions=[[-15., -2., -15.], [15., -2., -15.],
                                      [15., -2., 15.], [-15., -2., 15.]],
        triangles=[[0, 1, 2], [0, 2, 3]], yaw=0., pitch=-.15,
        length=5., minimum=.2, maximum=30., fov_x=1.35, focus=.3,
        viewport=[1280, 720], aspect=1280 / 720,
    )


def normal(native, frames):
    original = view.verified_digits
    cache_sizes = []

    def observe(sprites, live):
        cache_sizes.append(len(live))
        return original(sprites, live)

    view.verified_digits = observe
    try:
        rows, hits = view.run_camera(native, geometry(), frames)
    finally:
        view.verified_digits = original
    assert len(rows) == len(frames) and len(hits) == 80 and len(cache_sizes) == len(frames)
    assert any(row["authoritativeDigits"] for row in rows)
    payload = json.dumps([rows, hits], separators=(",", ":"), allow_nan=False).encode()
    return dict(frames=len(rows), hits=len(hits), digest=sha256(payload).hexdigest(),
                actual_sprites=sum(len(row["camera"]["sprites"]) for row in rows),
                live_lookup_peak=max(cache_sizes))


def stale(native, frames):
    original = DuelHud.visible
    saved = []
    inserted = []

    def inject(self, tick, live, frame):
        result = original(self, tick, live, frame)
        if tick == 2:
            sprites = frame["sprites"]
            assert sprites and sprites[0]["serial"] == 4
            saved.append(dict(sprites[0]))
        if tick == 40:
            assert len(saved) == 1 and all(s["serial"] != 4 for s in frame["sprites"])
            frame["sprites"].append(saved[0])
            inserted.append(tick)
        return result

    DuelHud.visible = inject
    try:
        try:
            view.run_camera(native, geometry(), frames[:64])
        except ValueError as failure:
            assert str(failure) == "unattributed hud glyph" and inserted == [40]
            return False
        assert inserted == [40]
        return True
    finally:
        DuelHud.visible = original


def main():
    runtime = Path(sys.argv[3]).resolve(strict=True)
    directory = os.add_dll_directory(str(runtime)) if os.name == "nt" else nullcontext()
    with directory:
        native = ctypes.CDLL(str(Path(sys.argv[1]).resolve(strict=True)))
        side = sys.argv[2]
        frames = snapshots(1200)
        result = normal(native, frames)
        accepted = stale(native, frames)
    assert accepted == (side == "old")
    if side == "new":
        assert result["live_lookup_peak"] <= 3
    else:
        assert result["live_lookup_peak"] == 80
    result["expired_actual_native_sprite_accepted"] = accepted
    print(json.dumps(result, sort_keys=True))

if __name__ == "__main__":
    main()
