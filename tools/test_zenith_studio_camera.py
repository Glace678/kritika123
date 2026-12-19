"""【模块职责】验证诊断快门的实体机位、视锥裁剪与老分块接口。
【上游入口与下游输出】使用可解析的原创三角形；输出可重跑的几何与逐像素断言。
【线程模型与不变量】单进程无硬件和网络；真正 8K 快门另在隔离工坊端到端采集。
【安全修改指南（供人类与轻量 AI 阅读）】保持后方、近裁面、错误机位控制及默认分块兼容测试。
"""

import unittest

import numpy as np

from zenith.optics.studio_camera import StudioCamera, frustum, pixels, project, triangulate
from zenith.optics.tiled_photo import fitted, tile


def sample(**changes):
    return StudioCamera.parse(dict(focal=50, x=0., y=0., z=0., yaw=0., pitch=0., roll=0.) | changes)


class StudioCameraChecks(unittest.TestCase):
    def test_bounds_are_finite_and_match_controls(self):
        sample(focal=16, x=-.7, y=.7, z=.8, yaw=-180, pitch=80, roll=180)
        for changes in ({"x": True}, {"focal": 15}, {"yaw": 181}, {"roll": "90"},
                        {"z": float("nan")}, {"y": float("inf")}, {"type": "legacy"}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                sample(**changes)

    def test_36mm_horizontal_gate_and_roll(self):
        model = np.array([[-1., -.4, 0], [1., -.4, 0], [0., .4, 0]])
        faces = np.array([[0, 1, 2]])
        near, order = project(sample(focal=16), model, model, faces, 800, 600)
        long, _ = project(sample(focal=50), model, model, faces, 800, 600)
        self.assertEqual(order.tolist(), [0])
        ratio = (long[0, 1, 0] - long[0, 0, 0]) / (near[0, 1, 0] - near[0, 0, 0])
        self.assertAlmostEqual(ratio, 50 / 16)
        rotated, _ = project(sample(focal=16, roll=90), model, model, faces, 800, 600)
        centered = near - [400, 300, 0]
        np.testing.assert_allclose(rotated[0, :, 0] - 400, -centered[0, :, 1])
        np.testing.assert_allclose(rotated[0, :, 1] - 300, centered[0, :, 0])
        self.assertTrue(np.all((rotated[..., 2] > 0.) & (rotated[..., 2] < 1.)))

    def test_clipping_keeps_owner_and_valid_depth(self):
        view = np.array([[-.2, -.33, -.1], [.3, -.25, .75], [.02, .42, .44],
                         [-.1, -.1, -.3], [.1, -.1, -.3], [0., .1, -.3]])
        faces = np.arange(6).reshape(2, 3)
        cropped, order = triangulate(view, faces, frustum(2.7, 4 / 3))
        self.assertGreater(len(cropped), 1)
        self.assertEqual(set(order), {0})
        rgb = pixels(cropped, 800, 600, 2.7)
        self.assertTrue(np.isfinite(rgb).all())
        low = rgb.min(axis=(0, 1))
        high = rgb.max(axis=(0, 1))
        self.assertTrue(np.all(low >= -1e-9))
        self.assertTrue(np.all(high <= np.array([800, 600, 1]) + 1e-9))

    def test_excluded_full_face_does_not_become_geometry(self):
        view = np.array([[-.1, -.1, -.3], [.1, -.1, -.3], [0., .1, -.3]])
        with self.assertRaisesRegex(ValueError, "does not see"):
            triangulate(view, [[0, 1, 2]], frustum(1., 1.6))

    def test_old_scene_tuple_and_nonempty_studio(self):
        shape = np.array([[-1., -.4, 0.], [1., -.4, 0.], [0., .4, 0.]])
        inds = np.array([[0, 1, 2]])
        old = fitted(shape, shape, inds, 120, 72)
        new = fitted(shape, shape, inds, 120, 72, camera=sample(focal=16))
        self.assertEqual(len(old), 3)
        self.assertEqual(len(new), 4)
        left, right = [tile(scene, 0, 0, 60, 36) for scene in (old, new)]
        self.assertFalse(np.array_equal(left, right))
        seam = tile(new, 0, 0, 31, 36)
        np.testing.assert_array_equal(seam, right[:, :31])


if __name__ == "__main__":
    unittest.main()
