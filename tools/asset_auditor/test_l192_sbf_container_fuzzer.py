# 【模块职责】验证 0xFE126 SBF4/SB4 前置边界校验器、12 类变异拦截、0 误报与 Repro 复现能力。
# 【上游入口与下游输出】通过 importlib 动态加载 sbf_container_fuzzer.py 并复用 compile_sbf4 基线样例。
# 【线程模型与不变量】所有临时文件仅写 pytest tmp_path，不改动仓内任何既有代码或资产文件。
# 【安全修改指南】禁止放宽 12 类故障码或误报断言；运行 pytest tools/asset_auditor/test_l192_sbf_container_fuzzer.py -v。
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import random
import subprocess
import sys

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
FUZZER_PATH = Path(__file__).resolve().with_name("sbf_container_fuzzer.py")
KTOOLS_DIR = REPO_ROOT / "kritika_test" / "tools"
TOOLS_DIR = REPO_ROOT / "tools"


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


fuzzer_mod = _load_module("l192_sbf_container_fuzzer", FUZZER_PATH)


def _load_compiler_and_roundtrip():
    if str(KTOOLS_DIR) not in sys.path:
        sys.path.insert(0, str(KTOOLS_DIR))
    if str(TOOLS_DIR) not in sys.path:
        sys.path.insert(0, str(TOOLS_DIR))
    compile_sbf4 = _load_module("l192_compile_sbf4", KTOOLS_DIR / "compile_sbf4.py")
    p9_sb4 = _load_module("l192_p9_sb4", TOOLS_DIR / "p9_sb4.py")
    rt_samples = _load_module("l192_rt_samples", TOOLS_DIR / "tests_p19" / "sbf4_roundtrip.py")
    return compile_sbf4, p9_sb4, rt_samples


def test_builtin_skeleton_and_hash_parity():
    _, p9_sb4, _ = _load_compiler_and_roundtrip()
    for label in ("Action", "Radius", "ExportedMap", "Id", "Params", "SkillId", "中文标签"):
        assert fuzzer_mod.sbf4_hash(label) == p9_sb4.chunk_name_hash(label)
    data, _ = fuzzer_mod.build_valid_skeleton(depth=3)
    result = fuzzer_mod.SbfContainerValidator().validate(data)
    assert result.ok is True
    assert result.fault_code == "OK"
    assert result.node_count >= 4
    assert result.max_depth_seen == 3


@pytest.mark.parametrize("mutation_class,expected_fault", fuzzer_mod.ALL_MUTATION_CLASSES)
def test_all_12_mutation_classes_intercepted_with_exact_fault_code(mutation_class: str, expected_fault: str):
    rng = random.Random(19200 + hash(mutation_class) % 1000)
    validator = fuzzer_mod.SbfContainerValidator(max_depth=48)
    for _ in range(12):
        raw, expected = fuzzer_mod.mutate_case(rng, mutation_class)
        assert expected == expected_fault
        res = validator.validate(raw)
        assert res.ok is False
        assert res.fault_code == expected_fault, f"{mutation_class}: got {res}"


def test_configurable_depth_48_vs_64_and_deep_recursion_bomb():
    depth_55, _ = fuzzer_mod.build_valid_skeleton(depth=55)
    res_48 = fuzzer_mod.SbfContainerValidator(max_depth=48).validate(depth_55)
    assert res_48.ok is False
    assert res_48.fault_code == fuzzer_mod.FAULT_RECURSION_DEPTH

    res_64 = fuzzer_mod.SbfContainerValidator(max_depth=64).validate(depth_55)
    assert res_64.ok is True
    assert res_64.max_depth_seen == 55

    # Deep bomb must be intercepted iteratively without Python RecursionError
    bomb, _ = fuzzer_mod.build_valid_skeleton(depth=120)
    res_bomb = fuzzer_mod.SbfContainerValidator(max_depth=64).validate(bomb)
    assert res_bomb.ok is False
    assert res_bomb.fault_code == fuzzer_mod.FAULT_RECURSION_DEPTH


def test_zero_false_positives_on_compiled_sbf4_baseline_samples():
    compile_sbf4, _, rt_samples = _load_compiler_and_roundtrip()
    default_validator = fuzzer_mod.SbfContainerValidator(max_depth=48, min_index_offset=20)
    compact_validator = fuzzer_mod.SbfContainerValidator(max_depth=48, min_index_offset=8)

    standard_samples = [
        ("ACTION", rt_samples.ACTION, True),
        ("DOUBLE", b"<x><v type='double' value='-0.0'/><v type='double' value='0.0'/></x>", False),
        ("PAIR_INT", rt_samples.pair_document("int", "20"), False),
        ("PAIR_SYM", rt_samples.pair_document("int", "Belt.Link.HIGH"), False),
        ("FLOAT4", b'<allm><BoxSize type="AllM::float4" value="(1,2.5,-3,4)"/></allm>', False),
        ("NPC_NEG1", (
            b'<allm><Npc type="array"><item type="Apple::Sdb::Npc">'
            b'<DeltaLevel type="uint32" value="-1.0"/></item></Npc></allm>'
        ), False),
        ("QUIZ", (
            b'<allm><QuizInfo type="array"><item type="Apple::Sdb::QuizInfo">'
            b'<ExampleInfos type="array"><item type="Apple::Sdb::QuizInfo::QuizExampleInfo">'
            b'<ExampleId type="wstring" value="Example01"/>'
            b'<ExampleName type="float" value="Quiz.QuizInfo.Quiz01.Example01"/>'
            b'</item></ExampleInfos></item></QuizInfo></allm>'
        ), False),
        ("SUBMISSION", (
            b'<allm><SubMissionInfo type="array"><item type="Apple::Sdb::SubMissionInfo">'
            b'<CompleteCondition type="Apple::Sdb::SubMissionInfo::Condition">'
            b'<SkillCondition type="Apple::Sdb::SubMission::Condition::SkillConditionInfo">'
            b'<SkillId type="int" value="BurstCharge"/><UseSkillCount type="int" value="20"/>'
            b'</SkillCondition></CompleteCondition></item></SubMissionInfo></allm>'
        ), False),
    ]
    for label, xml_bytes, is_action in standard_samples:
        compiled = compile_sbf4.compile_xml_bytes(xml_bytes, is_action=is_action)
        res = default_validator.validate(compiled)
        assert res.ok is True, f"False positive on {label}: {res}"

    compact_samples = [
        ("SMALL_U16", b"<x><v type='uint16' value='007'/></x>"),
        ("INT2", b'<allm><BoxSize type="int2" value="(-17, 19)"/></allm>'),
        ("FLOAT2", b'<allm><BoxSize type="float2" value="(1.25,-0)"/></allm>'),
        ("FLOAT3", b'<allm><BoxSize type="float3" value="(0.1,0.1,0.1)"/></allm>'),
    ]
    for label, xml_bytes in compact_samples:
        compiled = compile_sbf4.compile_xml_bytes(xml_bytes, is_action=False)
        res = compact_validator.validate(compiled)
        assert res.ok is True, f"False positive on compact {label}: {res}"


def test_deterministic_fuzz_600_cases_performance_and_repeatability():
    s1 = fuzzer_mod.SbfContainerFuzzer(seed=192).run(count=600)
    s2 = fuzzer_mod.SbfContainerFuzzer(seed=192).run(count=600)
    assert s1.total_cases == 600
    assert s1.intercepted == 600
    assert s1.escapes == 0
    assert s1.uncaught_exceptions == 0
    assert s1.interception_rate == 1.0
    assert s1.elapsed_seconds < 5.0
    assert s1.fault_counts == s2.fault_counts
    assert s1.class_counts == s2.class_counts
    for _, fault_code in fuzzer_mod.ALL_MUTATION_CLASSES:
        assert s1.fault_counts.get(fault_code, 0) > 0, f"missing coverage for {fault_code}"


def test_repro_corpus_persistence_and_replay(tmp_path: Path):
    # Force a simulated escape by wrapping validator to accept once, verifying Repro Corpus write + replay
    fuzzer = fuzzer_mod.SbfContainerFuzzer(seed=77, repro_dir=tmp_path)
    original_validate = fuzzer.validator.validate
    calls = {"n": 0}

    def flaky_validate(raw: bytes):
        calls["n"] += 1
        if calls["n"] == 1:
            return fuzzer_mod.ValidationResult(ok=True, fault_code="OK")
        return original_validate(raw)

    fuzzer.validator.validate = flaky_validate
    summary = fuzzer.run(count=14)
    assert summary.escapes == 1
    assert len(summary.repro_files) == 1
    repro_path = Path(summary.repro_files[0])
    assert repro_path.is_file()
    recorded = json.loads(repro_path.read_text(encoding="utf-8"))
    assert recorded["seed"] == 77
    assert recorded["case_id"] == 0
    assert recorded["actual_result"] == "OK"
    assert len(bytes.fromhex(recorded["hex_dump"])) == recorded["byte_len"]

    replay = fuzzer_mod.replay_repro_corpus(repro_path)
    assert replay["replay"]["ok"] is False
    assert replay["replay"]["fault_code"] == recorded["expected_fault"]


def test_audit_mode_single_file_and_directory(tmp_path: Path):
    good, _ = fuzzer_mod.build_valid_skeleton(depth=2)
    bad, _ = fuzzer_mod.mutate_case(random.Random(192), "M05_PAYLOAD_STRLEN_OOB")
    good_file = tmp_path / "good.sbf4"
    bad_file = tmp_path / "bad.sbf4"
    good_file.write_bytes(bytes(good))
    bad_file.write_bytes(bad)

    validator = fuzzer_mod.SbfContainerValidator()
    single = validator.audit_path(good_file)
    assert len(single) == 1 and single[0]["ok"] is True

    batch = validator.audit_path(tmp_path)
    by_name = {Path(item["path"]).name: item for item in batch}
    assert by_name["good.sbf4"]["ok"] is True
    assert by_name["bad.sbf4"]["ok"] is False
    assert by_name["bad.sbf4"]["fault_code"] == fuzzer_mod.FAULT_PAYLOAD_STRLEN_OOB


def test_cli_fuzz_audit_and_repro_entrypoints(tmp_path: Path):
    fuzz_run = subprocess.run(
        [sys.executable, str(FUZZER_PATH), "--fuzz", "--count", "600", "--seed", "192"],
        capture_output=True, text=True, check=False,
    )
    assert fuzz_run.returncode == 0, fuzz_run.stderr
    fuzz_json = json.loads(fuzz_run.stdout)
    assert fuzz_json["interception_rate"] == 1.0
    assert fuzz_json["uncaught_exceptions"] == 0
    assert fuzz_json["elapsed_seconds"] < 5.0

    good, _ = fuzzer_mod.build_valid_skeleton(depth=2)
    good_file = tmp_path / "sample.sbf4"
    good_file.write_bytes(bytes(good))
    audit_run = subprocess.run(
        [sys.executable, str(FUZZER_PATH), "--audit", str(good_file)],
        capture_output=True, text=True, check=False,
    )
    assert audit_run.returncode == 0, audit_run.stderr
    assert json.loads(audit_run.stdout)[0]["ok"] is True

    bad, expected = fuzzer_mod.mutate_case(random.Random(192), "M10_TRAILING_GARBAGE")
    rec = fuzzer_mod.ReproRecord(192, 9, "M10_TRAILING_GARBAGE", expected, "OK", bad.hex(), len(bad), "0" * 64)
    repro_file = fuzzer_mod.write_repro_corpus(tmp_path, rec)
    repro_run = subprocess.run(
        [sys.executable, str(FUZZER_PATH), "--repro", str(repro_file)],
        capture_output=True, text=True, check=False,
    )
    assert repro_run.returncode == 0, repro_run.stderr
    assert json.loads(repro_run.stdout)["replay"]["fault_code"] == expected
