# 【职责】锁定已证原生状态时钟修复只接受确切原文和唯一动作状态字段。
# 【上下游】调用原SBF4编译、独立回读和原生状态规则，使用自有最小XML。
# 【不变量】源SHA改变、不同拥有动作或字段不能绕过原严格数值拒绝；修复后另一时钟不变。
# 【修改指南】字段值须来自外部已验证的原生证据，夹具不证明商业源的数据。
from hashlib import sha256
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "kritika_test/tools"))
from compile_sbf4 import compile_xml_bytes
from sbf4_native_action_values import NATIVE_STATE_TIMES
from sbf4_roundtrip_verify import verify_bytes


def state(action, state_id, start, end):
    return f'<item type="Apple::Sdb::ActionInfo"><Id type="wstring" value="{action}"/>' \
           f'<States type="array"><item type="Apple::Sdb::ActionInfo::State">' \
           f'<Id type="wstring" value="{state_id}"/><StartTime type="float" value="{start}"/>' \
           f'<EndTime type="float" value="{end}"/></item></States></item>'


class NativeStateTimes(unittest.TestCase):
    def test_exact_hash_multiple_actions_and_separate_end_time(self):
        body = state("A", "Move", "=-1", "0.6") + state("B", "Run", "-1", "-")
        raw = ('<allm version="(0,0)"><Id type="wstring" value="Owned"/>' +
               '<Actions type="array">' + body + '</Actions></allm>').encode()
        rules = (("A", "Move", "StartTime", "=-1"), ("B", "Run", "EndTime", "-"))
        normalized = raw.replace(b'value="=-1"', b'value="0"').replace(b'value="-"', b'value="0"')
        with patch.dict(NATIVE_STATE_TIMES, {"Owned": (sha256(raw).hexdigest(), rules)}):
            binary = compile_xml_bytes(raw, is_action=True)
            self.assertEqual(binary, compile_xml_bytes(normalized, is_action=True))
            verify_bytes(raw, binary, is_action=True)
            edited = raw.replace(b"</allm>", b"<!--different source--></allm>")
            with self.assertRaises(ValueError):
                compile_xml_bytes(edited, is_action=True)


if __name__ == "__main__":
    unittest.main()
