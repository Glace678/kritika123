# 【模块职责】提供零外部依赖的 P18 见证机读诊断信封、ULP 距离、用例哈希与断言助手。
# 【上游入口与下游输出】4 个锁内 P18 见证脚本与 shore_witness 门禁包装 → 规范化 JSON 信封及自测报告。
# 【线程模型与不变量】纯函数与不可变信封字典，线程安全；任何数值/NaN 均输出合法严格 JSON。
# 【安全修改指南】保持纯标准库实现与 9 字段信封契约不变，修改后须通过 unittest 自测。
"""L184 机读诊断信封模块：为 P18 见证脚本提供精确 ULP、相对误差、用例哈希与结构化断言。"""

from __future__ import annotations

import ast
import hashlib
import io
import json
import math
import operator
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from typing import Any, Callable

REQUIRED_ENVELOPE_FIELDS = (
    "check", "expected", "actual", "abs_err", "rel_err",
    "ulp", "case_hash", "seed", "message",
)
_SIGN_BIT = 1 << 63
_MAGNITUDE_MASK = _SIGN_BIT - 1


def _is_real_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _float_to_ordered_int(value: float) -> int:
    if value == 0.0:
        return 0
    bits = struct.unpack(">Q", struct.pack(">d", value))[0]
    return -(bits & _MAGNITUDE_MASK) if (bits & _SIGN_BIT) else bits


def ulp_distance(a: float, b: float) -> int | None:
    """基于 IEEE-754 双精度位模式精确计算两数的 ULP 距离；NaN/Inf 返回 None。"""
    if not (_is_real_number(a) and _is_real_number(b)):
        return None
    try:
        fa, fb = float(a), float(b)
    except (OverflowError, TypeError, ValueError):
        return None
    if not (math.isfinite(fa) and math.isfinite(fb)):
        return None
    return abs(_float_to_ordered_int(fa) - _float_to_ordered_int(fb))


def _json_safe(value: Any) -> Any:
    if isinstance(value, float):
        return value if math.isfinite(value) else str(value)
    if isinstance(value, (str, int, bool)) or value is None:
        return value
    if isinstance(value, bytes):
        return value.hex()
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    if isinstance(value, set):
        return sorted((_json_safe(v) for v in value), key=str)
    return str(value)


def compute_case_hash(payload: dict[str, Any]) -> str:
    """基于规范化 JSON（sort_keys=True）计算确定性 SHA-256 截断 16 位十六进制哈希。"""
    canonical = json.dumps(
        _json_safe(payload),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def _numeric_errors(
    expected: Any, actual: Any
) -> tuple[float | None, float | None, int | None]:
    if not (_is_real_number(expected) and _is_real_number(actual)):
        return None, None, None
    try:
        fe, fa = float(expected), float(actual)
    except (OverflowError, TypeError, ValueError):
        return None, None, None
    if not (math.isfinite(fe) and math.isfinite(fa)):
        return None, None, None
    abs_err = abs(fa - fe)
    denom = abs(fe)
    if abs_err == 0.0:
        rel_err: float | None = 0.0
    elif denom > 0.0:
        rel_err = abs_err / denom
    else:
        rel_err = None
    return abs_err, rel_err, ulp_distance(fe, fa)


def build_envelope(
    check: str, expected: Any, actual: Any, *,
    seed: Any = None, case: dict[str, Any] | None = None, message: str = "",
) -> dict[str, Any]:
    """构造包含完整 9 字段的标准机读诊断信封字典。"""
    abs_err, rel_err, ulp = _numeric_errors(expected, actual)
    safe_expected, safe_actual = _json_safe(expected), _json_safe(actual)
    hash_input: dict[str, Any] = {
        "check": check, "expected": safe_expected, "actual": safe_actual, "seed": seed,
    }
    if case is not None:
        hash_input["case"] = case
    return {
        "check": check, "expected": safe_expected, "actual": safe_actual,
        "abs_err": abs_err, "rel_err": rel_err, "ulp": ulp,
        "case_hash": compute_case_hash(hash_input),
        "seed": _json_safe(seed), "message": message or f"{check} failed",
    }


class WitnessAssertionError(AssertionError):
    """携带标准机读 JSON 诊断信封的见证断言异常。"""

    def __init__(self, envelope: dict[str, Any]) -> None:
        self.envelope = envelope
        self.json_line = json.dumps(
            envelope, ensure_ascii=False, allow_nan=False, sort_keys=True
        )
        super().__init__(self.json_line)


def _fail(
    check: str, expected: Any, actual: Any, *,
    seed: Any = None, case: dict[str, Any] | None = None, message: str = "",
) -> None:
    raise WitnessAssertionError(
        build_envelope(check, expected, actual, seed=seed, case=case, message=message)
    )


def _assert_cmp(
    actual: Any, bound: Any, op: Callable[[Any, Any], bool], symbol: str, *,
    check: str, seed: Any = None, case: dict[str, Any] | None = None, message: str = "",
) -> None:
    if not (_is_real_number(actual) and _is_real_number(bound)):
        _fail(check, bound, actual, seed=seed, case=case, message=message)
    fa, fb = float(actual), float(bound)
    if not (math.isfinite(fa) and math.isfinite(fb) and op(actual, bound)):
        detail = message or f"{check}: actual={actual} violates {symbol} {bound}"
        _fail(check, bound, actual, seed=seed, case=case, message=detail)


def assert_close(
    actual: float, expected: float, *, abs_tol: float = 1e-12, rel_tol: float = 0.0,
    strict: bool = False, check: str = "assert_close", seed: Any = None,
    case: dict[str, Any] | None = None, message: str = "",
) -> None:
    """断言两数值在绝对/相对容差内接近，超差或出现 NaN/Inf 时抛出标准信封。"""
    if not (_is_real_number(actual) and _is_real_number(expected)):
        _fail(check, expected, actual, seed=seed, case=case, message=message)
    fa, fe = float(actual), float(expected)
    if not (math.isfinite(fa) and math.isfinite(fe)):
        _fail(check, expected, actual, seed=seed, case=case, message=message)
    bound = max(abs_tol, rel_tol * max(abs(fa), abs(fe)))
    diff = abs(fa - fe)
    ok = diff < bound if strict else diff <= bound
    if not ok:
        detail = message or f"{check}: |{fa} - {fe}|={diff} exceeds tol={bound}"
        _fail(check, expected, actual, seed=seed, case=case, message=detail)


def assert_le(
    actual: Any, upper: Any, *, check: str = "assert_le", seed: Any = None,
    case: dict[str, Any] | None = None, message: str = "",
) -> None:
    _assert_cmp(actual, upper, operator.le, "<=", check=check, seed=seed, case=case, message=message)


def assert_ge(
    actual: Any, lower: Any, *, check: str = "assert_ge", seed: Any = None,
    case: dict[str, Any] | None = None, message: str = "",
) -> None:
    _assert_cmp(actual, lower, operator.ge, ">=", check=check, seed=seed, case=case, message=message)


def assert_lt(
    actual: Any, upper: Any, *, check: str = "assert_lt", seed: Any = None,
    case: dict[str, Any] | None = None, message: str = "",
) -> None:
    _assert_cmp(actual, upper, operator.lt, "<", check=check, seed=seed, case=case, message=message)


def assert_gt(
    actual: Any, lower: Any, *, check: str = "assert_gt", seed: Any = None,
    case: dict[str, Any] | None = None, message: str = "",
) -> None:
    _assert_cmp(actual, lower, operator.gt, ">", check=check, seed=seed, case=case, message=message)


def assert_eq(
    actual: Any, expected: Any, *, check: str = "assert_eq", seed: Any = None,
    case: dict[str, Any] | None = None, message: str = "",
) -> None:
    if actual != expected:
        detail = message or f"{check}: expected={expected!r}, actual={actual!r}"
        _fail(check, expected, actual, seed=seed, case=case, message=detail)


def assert_true(
    condition: Any, *, check: str = "assert_true", expected: Any = True,
    actual: Any = None, seed: Any = None, case: dict[str, Any] | None = None,
    message: str = "",
) -> None:
    if not bool(condition):
        observed = bool(condition) if actual is None else actual
        detail = message or f"{check}: condition is falsy"
        _fail(check, expected, observed, seed=seed, case=case, message=detail)


def exception_to_envelope(
    exc: BaseException, *, check: str = "witness.exception",
    seed: Any = None, case: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """将任意异常（含 WitnessAssertionError）统一为标准诊断信封。"""
    if isinstance(exc, WitnessAssertionError):
        return exc.envelope
    return build_envelope(
        check, "ok", f"{type(exc).__name__}: {exc}",
        seed=seed, case=case, message=str(exc) or type(exc).__name__,
    )


def emit_failure_diagnostic(
    exc: BaseException, *, proof_path: Path | None = None,
    partial_proof: dict[str, Any] | None = None,
    check: str = "witness.exception", seed: Any = None, stream: Any = None,
) -> dict[str, Any]:
    """向 stderr 输出单行 JSON 诊断信封，并可选写入 proof.json 的 diagnostics 列表。"""
    envelope = exception_to_envelope(exc, check=check, seed=seed)
    line = json.dumps(envelope, ensure_ascii=False, allow_nan=False, sort_keys=True)
    print(line, file=(sys.stderr if stream is None else stream))
    if proof_path is not None:
        payload = dict(partial_proof) if partial_proof is not None else {}
        diagnostics = list(payload.get("diagnostics", []))
        diagnostics.append(envelope)
        payload["diagnostics"] = diagnostics
        proof_path.parent.mkdir(parents=True, exist_ok=True)
        proof_path.write_text(
            json.dumps(payload, ensure_ascii=False, allow_nan=False, indent=2) + "\n",
            encoding="utf-8",
        )
    return envelope


def wrap_shore_witness_output(
    proof: dict[str, Any], *, min_clearance: float = 1.0, seed: Any = None
) -> list[dict[str, Any]]:
    """在不修改 shore_witness.py 的前提下，将其输出封装为标准诊断信封列表。"""
    diagnostics: list[dict[str, Any]] = []
    for step in ("native", "independent", "ffm", "cli", "browser"):
        val = proof.get(step)
        if isinstance(val, dict) and "failure" in val:
            diagnostics.append(
                build_envelope(
                    f"shore_witness.{step}", "ok", val["failure"],
                    seed=seed, case={"step": step}, message=f"shore_witness step {step} failed",
                )
            )
    indep = proof.get("independent")
    if isinstance(indep, dict) and "min_normalized_clearance" in indep:
        dist = indep["min_normalized_clearance"]
        if not (_is_real_number(dist) and math.isfinite(float(dist)) and dist >= min_clearance):
            diagnostics.append(
                build_envelope(
                    "shore_witness.independent.min_normalized_clearance",
                    min_clearance, dist, seed=seed,
                    case={"trace_sha256": indep.get("trace_sha256")},
                    message="cloth capsule normalized clearance below touch threshold",
                )
            )
    br = proof.get("browser")
    if isinstance(br, dict) and "failure" not in br:
        _check_shore_browser(br, diagnostics, seed)
    return diagnostics


def _check_shore_browser(
    br: dict[str, Any], diagnostics: list[dict[str, Any]], seed: Any
) -> None:
    if br.get("errors"):
        diagnostics.append(
            build_envelope(
                "shore_witness.browser.errors", 0, len(br["errors"]),
                seed=seed, case={"errors": br["errors"]},
                message="shore_witness browser reported page errors",
            )
        )
    if br.get("changed_pixels", 0) <= 0:
        diagnostics.append(
            build_envelope(
                "shore_witness.browser.changed_pixels", 1, br.get("changed_pixels", 0),
                seed=seed, message="shore_witness browser canvas did not change",
            )
        )
    if br.get("reset_to_dry") is not True:
        diagnostics.append(
            build_envelope(
                "shore_witness.browser.reset_to_dry", True, br.get("reset_to_dry"),
                seed=seed, message="shore_witness browser failed to reset to dry state",
            )
        )
    if br.get("broken", 0) != 0:
        diagnostics.append(
            build_envelope(
                "shore_witness.browser.broken", 0, br.get("broken"),
                seed=seed, message="shore_witness browser reported broken constraints",
            )
        )


class TestL184Diagnostics(unittest.TestCase):
    """内置自测：验证 ULP、相对误差除零防护、哈希确定性、信封序列化与 shore_witness 包装。"""

    def test_ulp_distance_exact_and_edge_cases(self) -> None:
        self.assertEqual(ulp_distance(0.0, 0.0), 0)
        self.assertEqual(ulp_distance(0.0, -0.0), 0)
        self.assertEqual(ulp_distance(1.0, 1.0 + math.ulp(1.0)), 1)
        self.assertEqual(ulp_distance(1.0, math.nextafter(1.0, 0.0)), 1)
        self.assertEqual(ulp_distance(-math.ulp(0.0), math.ulp(0.0)), 2)
        self.assertIsNone(ulp_distance(float("nan"), 1.0))
        self.assertIsNone(ulp_distance(1.0, float("nan")))
        self.assertIsNone(ulp_distance(float("inf"), 1.0))
        self.assertIsNone(ulp_distance(-float("inf"), float("inf")))

    def test_rel_err_zero_division_guard_and_nan_json_safety(self) -> None:
        env_zero = build_envelope("zero_exact", 0.0, 0.0)
        self.assertEqual((env_zero["abs_err"], env_zero["rel_err"], env_zero["ulp"]), (0.0, 0.0, 0))
        env_div0 = build_envelope("zero_expected", 0.0, 1e-6)
        self.assertAlmostEqual(env_div0["abs_err"], 1e-6)
        self.assertIsNone(env_div0["rel_err"])
        self.assertIsNotNone(env_div0["ulp"])
        with self.assertRaises(WitnessAssertionError) as ctx:
            assert_close(float("nan"), 1.0, check="nan_guard")
        parsed = json.loads(str(ctx.exception))
        self.assertEqual(parsed["actual"], "nan")
        self.assertIsNone(parsed["ulp"])

    def test_case_hash_deterministic(self) -> None:
        h1 = compute_case_hash({"b": 2, "a": [1, 3]})
        h2 = compute_case_hash({"a": [1, 3], "b": 2})
        h3 = compute_case_hash({"a": [1, 4], "b": 2})
        self.assertEqual(len(h1), 16)
        self.assertEqual(h1, h2)
        self.assertNotEqual(h1, h3)

    def test_assertion_helpers_and_json_envelope(self) -> None:
        assert_close(1.0, 1.0 + 1e-13, abs_tol=1e-12, check="ok_close")
        assert_le(1.0, 1.0, check="ok_le")
        assert_ge(2.0, 1.0, check="ok_ge")
        assert_lt(0.5, 1.0, check="ok_lt")
        assert_gt(1.5, 1.0, check="ok_gt")
        assert_eq(42, 42, check="ok_eq")
        assert_true(True, check="ok_true")
        with self.assertRaises(WitnessAssertionError) as ctx:
            assert_close(1.0 + 4 * math.ulp(1.0), 1.0, abs_tol=0.0, check="ulp_fail", seed=1808)
        parsed = json.loads(str(ctx.exception))
        for field in REQUIRED_ENVELOPE_FIELDS:
            self.assertIn(field, parsed)
        self.assertEqual((parsed["check"], parsed["ulp"], parsed["seed"]), ("ulp_fail", 4, 1808))

    def test_emit_failure_diagnostic_stderr_and_proof_json(self) -> None:
        buf = io.StringIO()
        with tempfile.TemporaryDirectory() as tmp:
            proof_path = Path(tmp) / "proof.json"
            try:
                assert_lt(2e-12, 1e-12, check="economy.max_stat_ratio_error", seed=7)
            except WitnessAssertionError as exc:
                emit_failure_diagnostic(
                    exc, proof_path=proof_path, partial_proof={"levels": 61}, stream=buf
                )
            stderr_env = json.loads(buf.getvalue().strip())
            proof_data = json.loads(proof_path.read_text(encoding="utf-8"))
        self.assertEqual(proof_data["levels"], 61)
        self.assertEqual(proof_data["diagnostics"], [stderr_env])
        for field in REQUIRED_ENVELOPE_FIELDS:
            self.assertIn(field, stderr_env)

    def test_wrap_shore_witness_output(self) -> None:
        ok_proof = {
            "native": {"ok": True},
            "independent": {"min_normalized_clearance": 1.05, "trace_sha256": "abc"},
            "browser": {"errors": [], "changed_pixels": 420, "reset_to_dry": True, "broken": 0},
        }
        self.assertEqual(wrap_shore_witness_output(ok_proof), [])
        bad_proof = {
            "native": {"failure": "exit 1"},
            "independent": {"min_normalized_clearance": 0.92, "trace_sha256": "def"},
            "browser": {"errors": ["boom"], "changed_pixels": 0, "reset_to_dry": False, "broken": 2},
        }
        envelopes = wrap_shore_witness_output(bad_proof, seed=99)
        self.assertEqual(len(envelopes), 6)
        for env in envelopes:
            parsed = json.loads(json.dumps(env, allow_nan=False))
            for field in REQUIRED_ENVELOPE_FIELDS:
                self.assertIn(field, parsed)
            self.assertEqual(parsed["seed"], 99)

    def test_in_lock_witness_scripts_zero_bare_asserts(self) -> None:
        p18_dir = Path(__file__).resolve().parent
        for name in (
            "atlas_witness.py",
            "camera_gallery_witness.py",
            "economy_witness.py",
            "stage_stream_witness.py",
        ):
            tree = ast.parse((p18_dir / name).read_text(encoding="utf-8"))
            bare = [n.lineno for n in ast.walk(tree) if isinstance(n, ast.Assert) and n.msg is None]
            self.assertEqual(bare, [], f"{name} still has bare asserts at lines {bare}")


if __name__ == "__main__":
    unittest.main()
