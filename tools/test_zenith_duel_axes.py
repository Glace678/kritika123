# 【模块职责】查证 DUL1 地面轴、高度轴及速度在展示边界只换序一次。
# 【上游入口与下游输出】使用冻结的原生练习库、非共面地图合成样本和真实历史修正。
# 【线程模型与不变量】单进程隔离房间；帧摘要不变，未修正反例必须出现展示分歧。
# 【安全修改指南】不要用静止演员或 y=z 向量替代测试中的非对称样本。

import ctypes as ct
import os
from math import cos, sin, tau
from pathlib import Path
import unittest

from zenith_duel_axes import world_xyz
from zenith_physics_camera import Control, DuelCamera
from zenith_physics_duel import configure, replay
from zenith_physics_hud import DuelHud
from zenith_pad_projection import edges, visible_edges
from zenith_position_timeline import RemotePresentation

ORIGIN = [5., 2., 9.]
SEATS = (91, 92)
COUNT = 24
FRAMES = [[4, 0], [4, 0]] + [[17, 2]] * (COUNT - 2)
GROUND = ([0., .2, 1.2, 2.1], 2, 2, 20., 20.)


class Probe:
    def __init__(self, camera):
        self.camera = camera
        self.inputs = {}

    def submit(self, tick, snapshot):
        self.inputs[tick] = snapshot
        self.camera.submit(tick, snapshot)


def timing():
    rows = []
    for tick in range(COUNT):
        instant = 65000. + tick * (1000. / 60.)
        rows.append([instant - 44.5, instant - .5, instant, instant - 36.])
    return dict(first_server_tick_ms=65000., timestamps_ms=rows, remote_seat=1)


def run(native, frames, revisions, show=True, remote=False):
    room = native.kpu_duel_create(*SEATS, 0)
    if not room:
        raise AssertionError("room allocation")
    try:
        if not show:
            return replay(native, room, frames, revisions)
        observer = ct.CDLL(str(Path(os.environ["ZENITH_PRACTICE_LIB"]).resolve(strict=True)))
        camera = DuelCamera(observer, dict(origin=ORIGIN), None, COUNT)
        captured = []

        def capture(status, function, arguments):
            # Observe a *completed* call on a separate ctypes function object. Never replace its status.
            if function is not observer.kpu_camera_step:
                raise AssertionError("wrong camera call")
            captured.append(Control.from_buffer_copy(arguments[1]))
            return status

        try:
            if remote:
                camera.presenter = RemotePresentation(timing(), GROUND, COUNT)
            probe = Probe(camera)
            observer.kpu_camera_step.errcheck = capture
            report = replay(native, room, frames, revisions, probe)
        finally:
            del observer.kpu_camera_step.errcheck
            camera.close()
        return report, camera.result(), probe.inputs, captured
    finally:
        native.kpu_duel_release(room)


class DUL1BoundaryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        library = Path(os.environ["ZENITH_PRACTICE_LIB"]).resolve(strict=True)
        cls.native = ct.CDLL(str(library))
        configure(cls.native)

    def test_axis_permutation_does_not_mutate_dul1_vector(self):
        raw = [7., 11., -13.]
        self.assertEqual(world_xyz(raw), (7., -13., 11.))
        self.assertEqual(raw, [7., 11., -13.])

    def test_native_ground_walk_and_knock_up_control(self):
        report, _, wire, controls = run(self.native, FRAMES, {})
        self.assertEqual(len(controls), COUNT)
        self.assertIsNone(self.native.kpu_camera_step.errcheck)
        a = wire[1]["actors"][0]
        self.assertEqual(a["position"][2], 0.)
        self.assertGreater(a["position"][1], 0.)
        self.assertEqual(controls[0].air_height, 0.)
        self.assertEqual(list(controls[0].first), [ORIGIN[0] + a["position"][0], ORIGIN[1],
                                                   ORIGIN[2] + a["position"][1]])
        b = wire[20]["actors"][1]
        x, z, y = b["position"]
        self.assertGreater(y, 0.)
        self.assertNotEqual(z, y)
        self.assertEqual(list(controls[19].second), [ORIGIN[0] + x, ORIGIN[1] + y, ORIGIN[2] + z])
        self.assertAlmostEqual(controls[19].air_height, y)
        self.assertEqual(report, run(self.native, FRAMES, {}, show=False))

    def test_camera_refuses_abandoned_branch_until_each_corrected_frame_is_replayed(self):
        _, _, states, _ = run(self.native, FRAMES, {})
        camera = DuelCamera(self.native, dict(origin=ORIGIN, viewport=[800, 600]), None, 6)
        self.addCleanup(camera.close)
        for tick in range(1, 7):
            camera.submit(tick, states[tick])
        original = list(camera.result()["frames"])
        camera.submit(3, states[3])
        with self.assertRaisesRegex(RuntimeError, "camera timeline incomplete"):
            camera.result()
        with self.assertRaisesRegex(RuntimeError, "camera correction outside saved timeline"):
            camera.submit(5, states[5])
        for tick in (4, 5, 6):
            camera.submit(tick, states[tick])
        self.assertEqual(camera.result()["frames"], original)
        with self.assertRaisesRegex(RuntimeError, "camera correction outside saved timeline"):
            camera.submit(7, states[7])

    def test_label_correction_cannot_reuse_old_hp_or_accept_missing_origin(self):
        hud = DuelHud(self.native, [800, 600])
        def submit(target, tick, hp):
            frame = dict(status=1, primary=(.25, .5), secondary=(.75, .5))
            state = dict(actors=[dict(fields=dict(hp=hp)), dict(fields=dict(hp=10000))])
            target.submit(tick, state, frame)
            return frame["sprites"]
        with self.assertRaisesRegex(RuntimeError, "label correction outside saved timeline"):
            submit(hud, 2, 9990)
        for tick in range(1, 7):
            submit(hud, tick, 10000 - 2 * tick)
        changed = submit(hud, 3, 9990)
        with self.assertRaisesRegex(RuntimeError, "label correction outside saved timeline"):
            submit(hud, 5, 9988)
        clean = DuelHud(self.native, [800, 600])
        submit(clean, 1, 9998)
        submit(clean, 2, 9996)
        self.assertEqual(changed, submit(clean, 3, 9990))
        for tick in range(4, 18):
            self.assertEqual(submit(hud, tick, 9990 - tick), submit(clean, tick, 9990 - tick))
        with self.assertRaisesRegex(RuntimeError, "label correction outside saved timeline"):
            submit(hud, 2, 9998)

    def test_relative_warning_rim_keeps_native_frame_order(self):
        _, _, states, _ = run(self.native, FRAMES, {})
        camera = DuelCamera(self.native, dict(origin=ORIGIN, aspect=16 / 9), None, 1)
        self.addCleanup(camera.close)
        camera.submit(1, states[1])
        frame = camera.result()["frames"][0]
        self.assertEqual(frame["status"], 1)
        center = camera.locate(states[1]["actors"][1])
        radius, half = .05, .08
        rings = []
        for height in (center[1] - half, center[1] + half):
            ring = [(center[0] + radius * cos(n * tau / 32), height,
                     center[2] + radius * sin(n * tau / 32)) for n in range(32)]
            rings.append(ring)
        expected = []
        for ring in rings:
            expected.extend(zip(ring, ring[1:] + ring[:1], strict=True))
        expected += [(rings[0][i], rings[1][i]) for i in (0, 8, 16, 24)]
        self.assertEqual(edges(center, (radius, half)), expected)
        result = visible_edges(camera, frame, states[1], (radius, half), (800, 450))
        self.assertEqual(len(result), 68)
        self.assertTrue(all(0 <= x <= 800 and 0 <= y <= 450
                            for segment in result for x, y in segment))
        self.assertEqual(visible_edges(camera, frame, states[1], (200., 200.), (800, 450)), ())

    def test_interpolation_uses_world_velocity_and_slope(self):
        presentation = RemotePresentation(timing(), GROUND, COUNT)
        presentation.clock[:2] = [{"target_tick": 1.}, {"target_tick": 1.5}]
        snapshot = {"actors": [{}, {"velocity": [48., 96., -24.]}]}
        points = [[1., 1., 1.], [5., 2., 9.]]
        presentation.project(1, snapshot, points)
        points[1] = [5., 2., 9.]
        snapshot["actors"][1]["velocity"] = [-48., 0., 0.]
        row = presentation.project(2, snapshot, points)
        self.assertAlmostEqual(row["sampled"][0], 5.2)
        self.assertAlmostEqual(row["sampled"][1], 1.95)
        self.assertAlmostEqual(row["sampled"][2], 9.2)
        self.assertAlmostEqual(row["floor"], (.2 * 5.2 + 1.2 * 9.2) / 20.)
        self.assertFalse(row["clipped"])

    def test_native_correction_restores_full_camera_frames(self):
        changed = [list(row) for row in FRAMES]
        changed[0][0] = 8
        clean, reference, _, _ = run(self.native, FRAMES, {}, remote=True)
        bad, displaced, _, _ = run(self.native, changed, {}, remote=True)
        corrected, restored, _, _ = run(self.native, changed, {5: [(1, SEATS[0], 4)]}, remote=True)
        self.assertNotEqual(bad["sha256_by_tick"], clean["sha256_by_tick"])
        self.assertNotEqual(displaced["frames"], reference["frames"])
        self.assertEqual(corrected, clean)
        self.assertEqual(restored["frames"], reference["frames"])
        self.assertTrue(all("presentation" in frame for frame in restored["frames"]))
        self.assertEqual(restored["corrected_steps"], 4)


if __name__ == "__main__":
    unittest.main()
