# 【模块职责】锁定独立混音器控制分派与错误不发事件的普通行为。
# 【上游入口与下游输出】直接调用自己的Events；使用无音频素材的普通控制样本。
# 【线程模型与不变量】合法控制只提交一个相应原生调用，拒绝未知模式和错误字段。
# 【安全修改指南】实际DLL与48kHz PCM的独立复测仍由Windows组件验收执行。
import unittest

from zenith_audio_native import Events, SURFACES


class Calls:
    def __init__(self):
        self.calls = []

    def kz_scene(self, *args):
        self.calls.append(("scene", *args))
        return 1

    def kz_strike(self, *args):
        self.calls.append(("strike", *args))
        return 1

    def kz_accent(self):
        self.calls.append(("accent",))
        return 1


class AudioDispatchTests(unittest.TestCase):
    def test_each_independent_control_and_invalid_inputs(self):
        native = Calls()
        events = Events(native, None, "intel-eco")
        events.apply(dict(op="scene", frame=0, direction=[1, 0, 0], meters=2, speed=0))
        events.apply(dict(op="strike", frame=0, surface="armor", impulse=120, combo=2, breaking=False))
        events.apply(dict(op="accent", frame=1))
        self.assertEqual(native.calls, [
            ("scene", 1., 0., 0., 2., 0.),
            ("strike", SURFACES.index("armor"), 120., 2, 0),
            ("accent",),
        ])
        for payload in (dict(op="unknown", frame=1),
                        dict(op="scene", frame=1, direction=[1, 0], meters=2, speed=0),
                        dict(op="accent", frame=1, extra=1),
                        dict(op="strike", frame=1, surface="armor", impulse=-1, combo=2, breaking=False),
                        dict(op="route", frame=1, slot="walk:water", impulse=120, combo=2,
                             breaking=False, length_ms=10)):
            with self.assertRaises(ValueError):
                events.apply(payload)
        self.assertEqual(len(native.calls), 3)


if __name__ == "__main__":
    unittest.main()
