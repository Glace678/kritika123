# 【模块职责】用手写明文证明原读值和无损目标不同，校验全量新覆盖目录拒绝未佐证数值。
# 【上游入口与下游输出】从正式单份/全量入口与独立 cursor 回读验证真实文件，不需要游戏原件。
# 【线程模型与不变量】只写新临时目录；无歧义输入可通过，旧热资源兼容路径字节不动。
# 【安全修改指南】先验证每个正例及反例；不能为一份新表静默删尾数、猜浮点向量或覆盖原件。
from collections import Counter
from hashlib import sha256
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

TOOLS = Path(__file__).resolve().parents[2] / "kritika_test/tools"
sys.path.insert(0, str(TOOLS))
from compile_sbf4 import compile_xml_bytes
from sbf4_roundtrip_verify import verify_bytes
from sbf4_audit import inspect_one

CASES = (
    ("float", "1.2broken", "numeric_text_not_fully_consumed"),
    ("float", "1Ff", "numeric_text_not_fully_consumed"),
    ("int", "3.9", "integer_truncated_or_wrapped"),
    ("uint", "-1", "integer_truncated_or_wrapped"),
    ("bool", "typo", "implicit_boolean"),
    ("bool", "FALSE", None),
    ("float3", "3", "implicit_vector_components"),
    ("int2", "(2,3,4)", "implicit_or_discarded_vector_components"),
    ("float3", "(1., -2.5f, 3e-5)", None),
    ("float", "-0.", None),
    ("uint", "0xff", None),
    ("int64", "9007199254740993.0", None),
    ("int64", "9007199254740993.5", "integer_truncated_or_wrapped"),
    ("double", "1 2", "numeric_text_not_fully_consumed"),
    ("float", "", "implicit_empty_number"),
)


def xml(kind, text):
    return f'<Fixture><Value type="{kind}" value="{text}"/></Fixture>'.encode()


def verify_cases():
    exact = compile_xml_bytes(xml("int64", "9007199254740993.0"))
    assert exact == compile_xml_bytes(xml("int64", "9007199254740993"))
    for kind, text, expected in CASES:
        raw = xml(kind, text)
        result = compile_xml_bytes(raw)
        review = Counter()
        verify_bytes(raw, result, is_action=False, source_review=review)
        assert review == (Counter({expected: 1}) if expected else Counter()), (kind, text, review)


def event_target(name, count, token, version="(0,0)"):
    return (f'<allm version="{version}"><EventOptionInfo type="array">'
            f'<item type="Apple::Sdb::EventOptionInfo"><Id type="wstring" value="{name}"/>'
            '<Condition type="Apple::Sdb::EventOptionInfo::ConditionInfo">'
            '<TargetCondition type="Apple::Sdb::EventOptionInfo::ConditionInfo::TargetConditionInfo">'
            '<TargetType type="TargetType" value="ENEMY"/>'
            f'<TargetCount type="int" value="{count}"/>'
            '<DistanceCondition type="SortType" value="ASCENDING"/>'
            f'<OnlyHitTarget type="bool" value="{token}"/>'
            '</TargetCondition></Condition></item></EventOptionInfo></allm>').encode()


def verify_native_event_target_values():
    from sbf4_numeric_source import SourceReview
    for owner, count, token in (("GoingWild", 100, "HIT"), ("EO_LG_FG_Lower_01", 1, "ture")):
        raw = event_target(owner, count, token)
        binary = compile_xml_bytes(raw)
        assert binary == compile_xml_bytes(event_target(owner, count, "true"))
        review = SourceReview()
        verify_bytes(raw, binary, is_action=False, source_review=review)
        assert not review and review.normalizations == {"native_event_option_only_hit_target_true": 1}
    negative = (
        event_target("EO_MYTH_FG_Lower_02", 1, "ture"),
        event_target("GoingWild", 1, "HIT"),
        event_target("GoingWild", 100, "ture"),
        event_target("GoingWild", 100, "HIT", "(1,0)"),
        event_target("GoingWild", 100, "HIT").replace(b'value="ASCENDING"', b'value="DESCENDING"'),
        event_target("GoingWild", 100, "HIT").replace(b'<OnlyHitTarget', b'<OtherFlag'),
        event_target("GoingWild", 100, "HIT").replace(b'<OnlyHitTarget', b'<OnlyHitTarget version="(0,0)"'),
    )
    for raw in negative:
        review = SourceReview()
        binary = compile_xml_bytes(raw)
        verify_bytes(raw, binary, is_action=False, source_review=review)
        assert review == {"implicit_boolean": 1} and not review.normalizations


def event_duration(owner, value="", version="(0,0)"):
    return (f'<allm version="{version}"><EventOptionInfo type="array">'
            f'<item type="Apple::Sdb::EventOptionInfo"><Id type="wstring" value="{owner}"/>'
            '<Condition type="Apple::Sdb::EventOptionInfo::ConditionInfo">'
            '<InvokeCondition type="InvokeConditionType" value="USE_SKILL"/>'
            '<AdditionalInvokeMatchingIds type="array">'
            '<item type="wstring" value="JOJARYONG"/></AdditionalInvokeMatchingIds>'
            f'<Duration type="float" value="{value}"/><OnceAvailableOnSector type="bool" value="false"/>'
            '<Probability type="float" value="1"/>'
            '<TargetCondition type="Apple::Sdb::EventOptionInfo::ConditionInfo::TargetConditionInfo">'
            '<TargetType type="TargetType" value="SELF"/><TargetCount type="int" value="1"/>'
            '<DistanceCondition type="SortType" value="ASCENDING"/><OnlyHitTarget type="bool" value="true"/>'
            '</TargetCondition><Conditions type="array"/></Condition></item></EventOptionInfo></allm>').encode()


def verify_native_event_duration_values():
    from sbf4_numeric_source import SourceReview
    raw = event_duration("AL_CO_HI_01")
    binary = compile_xml_bytes(raw)
    assert binary == compile_xml_bytes(event_duration("AL_CO_HI_01", "0"))
    proof = SourceReview()
    verify_bytes(raw, binary, is_action=False, source_review=proof)
    assert not proof and proof.normalizations == {"native_event_option_duration_zero": 1}
    negative = (
        event_duration("AL_CO_HI_05"),
        event_duration("AL_CO_HI_01", version="(1,0)"),
        raw.replace(b"JOJARYONG", b"OtherSkill"),
        raw.replace(b'value="USE_SKILL"', b'value="HIT"'),
        raw.replace(b'value="SELF"', b'value="ENEMY"'),
        raw.replace(
            b'<OnceAvailableOnSector type="bool" value="false"',
            b'<OnceAvailableOnSector type="bool" value="true"',
        ),
        raw.replace(b'<Probability type="float" value="1"', b'<Probability type="float" value="0.5"'),
    )
    for sample in negative:
        proof = SourceReview()
        verify_bytes(sample, compile_xml_bytes(sample), is_action=False, source_review=proof)
        assert proof == {"implicit_empty_number": 1} and not proof.normalizations


def verify_native_action_zero_requires_exact_source():
    from sbf4_numeric_source import SourceReview
    from sbf4_native_action_values import NATIVE_PLAYTIME_SOURCES

    assert len(NATIVE_PLAYTIME_SOURCES) >= 105
    raw = (
        '<allm version="(0,0)"><Id type="wstring" value="Event_Jumping_Stone"/>'
        '<Actions type="array"><item type="Apple::Sdb::ActionInfo">'
        '<Id type="wstring" value="RotationDown_Z_CW"/>'
        '<CanBeCounterAttacked value="false"/><ActionType type="actiontype" value="ALL"/>'
        '<SpeedDependency type="SpeedDependency" value="NONE"/>'
        '<AnimationPath type="resource" value=""/><PlayTime type="float" value=""/>'
        '<NextActionId type="wstring" value="DownEnd"/></item></Actions></allm>'
    ).encode()
    explicit = raw.replace(b'<PlayTime type="float" value=""', b'<PlayTime type="float" value="0"')
    binary = compile_xml_bytes(raw, is_action=True)
    assert binary == compile_xml_bytes(explicit, is_action=True)
    review = SourceReview()
    verify_bytes(raw, binary, is_action=True, source_review=review)
    assert review == {"implicit_empty_number": 1} and not review.normalizations
    review = SourceReview()
    verify_bytes(explicit, binary, is_action=True, source_review=review)
    assert not review


def verify_native_counter_attack_requires_exact_source():
    from sbf4_numeric_source import SourceReview

    raw = (
        '<allm version="(0,0)"><Id type="wstring" value="Rg08Boss_BlackWidow_Br"/>'
        '<Actions type="array"><item type="Apple::Sdb::ActionInfo">'
        '<Id type="wstring" value="Counter_Attack"/><PlayTime type="float" value="0.05wwww"/>'
        '<NextActionId type="wstring" value="Stand"/></item></Actions></allm>'
    ).encode()
    binary = compile_xml_bytes(raw, is_action=True)
    review = SourceReview()
    verify_bytes(raw, binary, is_action=True, source_review=review)
    assert review == {"numeric_text_not_fully_consumed": 1} and not review.normalizations
    explicit = raw.replace(b"0.05wwww", b"0.05")
    assert binary == compile_xml_bytes(explicit, is_action=True)


def verify_native_override_probability_requires_exact_source():
    from sbf4_numeric_source import SourceReview

    raw = (
        '<allm version="(0,0)"><Id type="wstring" value="DuelBoss_Yolana"/>'
        '<Actions type="array"><item type="Apple::Sdb::ActionInfo">'
        '<Id type="wstring" value="Follow_Al"/><OverrideNextActions type="array">'
        '<item type="Apple::Sdb::ActionInfo::OverrideNextAction">'
        '<ActionId type="wstring" value="Follow_Al_Walk"/>'
        '<Probability type="float" value="0.a"/></item></OverrideNextActions></item></Actions></allm>'
    ).encode()
    binary = compile_xml_bytes(raw, is_action=True)
    review = SourceReview()
    verify_bytes(raw, binary, is_action=True, source_review=review)
    assert review == {"numeric_text_not_fully_consumed": 1} and not review.normalizations


def verify_native_state_start_requires_exact_source():
    from sbf4_numeric_source import SourceReview

    raw = (
        '<allm version="(0,0)"><Id type="wstring" value="Rg09_MiniGuardian_C"/>'
        '<Actions type="array"><item type="Apple::Sdb::ActionInfo">'
        '<Id type="wstring" value="MiniGuardian_C_Atk03a"/><States type="array">'
        '<item type="Apple::Sdb::ActionInfo::State"><Id type="wstring" value="MoveToTargetPlayerFollow"/>'
        '<StartTime type="float" value=""/><EndTime type="float" value="0.8"/>'
        '<Params type="associative_array"/></item></States></item></Actions></allm>'
    ).encode()
    binary = compile_xml_bytes(raw, is_action=True)
    review = SourceReview()
    verify_bytes(raw, binary, is_action=True, source_review=review)
    assert review == {"implicit_empty_number": 1} and not review.normalizations


def verify_native_skill_distance_requires_proven_source():
    from compile_sbf4 import InvalidSourceField

    raw = (
        '<allm version="(0,0)"><Skills type="array"><item type="Apple::Sdb::Skill">'
        '<Id type="wstring" value="F_XSlash_Awaken"/><OwnerClassType type="wstring" value="F_WARRIOR"/>'
        '<EnableAutoTarget type="bool" value="false"/>'
        '<AutoTargetDistanceRange type="float2" value="(0.0.0)"/>'
        '<AutoTargetAngleRange type="float2" value="(0.0,0)"/>'
        '</item></Skills></allm>'
    ).encode()
    try:
        compile_xml_bytes(raw, is_action=False)
    except InvalidSourceField as refusal:
        assert refusal.vector_shape["expected_components"] == 2
    else:
        raise AssertionError("unproven skill vector was normalized")


def verify_native_projectile_speed_requires_exact_source():
    from sbf4_numeric_source import SourceReview

    raw = (
        '<allm version="(0,0)"><Projectile type="array"><item type="Apple::Sdb::Projectile">'
        '<Id type="wstring" value="EO_LG_FG_Weapon_01_Ready"/>'
        '<Speed type="float" value=""/><Duration type="float" value="1.2"/>'
        '</item></Projectile></allm>'
    ).encode()
    binary = compile_xml_bytes(raw, is_action=False)
    review = SourceReview()
    verify_bytes(raw, binary, is_action=False, source_review=review)
    assert review == {"implicit_empty_number": 1} and not review.normalizations


def verify_native_projectile_interval_requires_exact_source():
    from sbf4_numeric_source import SourceReview

    raw = (
        '<allm version="(0,0)"><Projectile type="array"><item type="Apple::Sdb::Projectile">'
        '<Id type="wstring" value="ParliamentElite_Bc_Atk03"/>'
        '<ReHitInterval type="uint32" value="0.14"/><Duration type="float" value="1.2"/>'
        '</item></Projectile></allm>'
    ).encode()
    binary = compile_xml_bytes(raw, is_action=False)
    review = SourceReview()
    verify_bytes(raw, binary, is_action=False, source_review=review)
    assert review == {"integer_truncated_or_wrapped": 1} and not review.normalizations


def verify_native_star_engrave_requires_original_exact_source():
    from collections import Counter
    from sbf4_schema import parse_xml

    raw = (
        '<allm version="(0,0)"><StarEngraveInfo>'
        '<item type="Apple::Sdb::StarEngraveInfo"><Id type="wstring" value="Fixture"/>'
        '<LevelInfos type="assortive_array">'
        '<item type="Apple::Sdb::StarEngraveInfo::EngraveLevelInfo">'
        '<RequiredGold value="100000"/></item>'
        '</LevelInfos></item></StarEngraveInfo></allm>'
    ).encode()
    normalized = Counter()
    tree = parse_xml(raw, type_normalizations=normalized)
    assert tree.find(".//RequiredGold").get("type") is None and not normalized
    try:
        compile_xml_bytes(raw)
    except ValueError as error:
        assert "Untyped leaf" in str(error)
    else:
        raise AssertionError("unproven untyped RequiredGold accepted")


def verify_native_monster_buff_requires_exact_source():
    from collections import Counter
    from sbf4_schema import parse_xml

    raw = (
        '<allm version="(0,0)"><Buffs type="array"><item type="Apple::Sdb::Buff">'
        '<Id type="wstring" value="Tiri_PlayerbuffRedPower"/><Levels type="array">'
        '<item type="Apple::Sdb::BuffInfo::LevelDef"><Level type="uint" value="1"/>'
        '<Params type="associative_array"><item type="pair">'
        '<key type="wstring" value="BuffId_1"/><value type="float" value="Tiri_PlayerbuffRedPower"/>'
        '</item></Params></item></Levels></item></Buffs></allm>'
    ).encode()
    normalized = Counter()
    tree = parse_xml(raw, type_normalizations=normalized)
    assert tree.find(".//Params/item/value").get("type") == "float" and not normalized
    with TemporaryDirectory() as work:
        source = Path(work) / "monster.xml"
        source.write_bytes(raw)
        output = Path(work) / "must-not-appear.sbf4"
        from compile_sbf4 import compile_job
        assert compile_job((source, output))["status"] == "failed" and not output.exists()


def verify_native_projectile_scale_requires_exact_source():
    from collections import Counter
    from sbf4_schema import parse_xml

    raw = (
        '<allm version="(0,0)"><Projectile type="array"><item type="Apple::Sdb::Projectile">'
        '<Id type="wstring" value="MegurangBoss_Atk05b"/>'
        '<Scale type="float3" value="(20, 20, 20"/></item></Projectile></allm>'
    ).encode()
    normalized = Counter()
    tree = parse_xml(raw, numeric_normalizations=normalized)
    assert tree.find(".//Scale").get("value") == "(20, 20, 20" and not normalized
    try:
        compile_xml_bytes(raw)
    except ValueError as error:
        assert "float3" in str(error)
    else:
        raise AssertionError("unproven projectile delimiter accepted")


def verify_unsigned_literals():
    from compile_sbf4 import compile_job

    with TemporaryDirectory() as work:
        root = Path(work)
        source = root / "validation.xml"
        valid = [("uint16", "65535u"), ("uint32", "0U"), ("uint32", "1000000U"),
                 ("uint64", "18446744073709551615U")]
        for kind, token in valid:
            source.write_bytes(xml(kind, token))
            output = root / (token + ".sbf4")
            assert compile_job((source, output))["status"] == "persisted_readback"
            assert output.read_bytes() == compile_xml_bytes(xml(kind, token[:-1]))
            verify_bytes(source.read_bytes(), output.read_bytes(), is_action=False)
        denied = [("uint32", "4294967296U"), ("uint16", "65536u"), ("uint32", "010U"),
                  ("uint32", "-1u"), ("uint32", "5.0u"), ("int", "5U"),
                  ("uint32", "5 U"), ("uint32", "5UU"), ("uint64", "18446744073709551616U")]
        for kind, token in denied:
            source.write_bytes(xml(kind, token))
            output = root / "must-not-appear.sbf4"
            assert compile_job((source, output))["status"] == "failed", (kind, token)
            assert not output.exists()


def full(source, destination):
    args = [sys.executable, str(TOOLS / "compile_sbf4.py"), "--batch", "--all-xml", "--jobs", "1"]
    return subprocess.run([*args, str(source), str(destination)], capture_output=True, text=True)


def verify_interval_catalog_owner():
    # Stage/Action declares seconds as a scalar; only the first-level Action catalog uses a pair.
    raw = b'<allm><Repeat><Interval type="float" value="3"/></Repeat></allm>'
    with TemporaryDirectory() as work:
        catalog = Path(work) / "Action" / "Common" / "Database"
        stage = Path("Stage/Action/room.xml")
        combat = Path("Action/Motions/skill.xml")
        for relative in (stage, combat):
            file = catalog / relative
            file.parent.mkdir(parents=True)
            file.write_bytes(raw)
        scalar = sha256(compile_xml_bytes(raw, is_action=False)).hexdigest()
        for root in (catalog, catalog / "Stage", (catalog / stage).parent):
            result = inspect_one((root, (catalog / stage).relative_to(root)))
            assert result["status"] == "verified" and result["binary_sha256"] == scalar
        for root in (catalog, catalog / "Action", (catalog / combat).parent):
            result = inspect_one((root, (catalog / combat).relative_to(root)))
            assert result["status"] == "needs_source_contract"
            assert result["source_review"] == {"implicit_vector_components": 1}


def verify_refusal_keeps_proven_fields():
    from compile_sbf4 import compile_job

    raw = event_target("GoingWild", 100, "HIT")
    raw = raw.replace(b"</allm>", b'<Unproven type="int" value=""/></allm>')
    with TemporaryDirectory() as work:
        src, dst = Path(work) / "typed.xml", Path(work) / "old.bin"
        src.write_bytes(raw)
        dst.write_bytes(b"previous verified output")
        row = compile_job((src, dst))
        assert row["status"] == "failed" and row["source_contract"] == {"implicit_empty_number": 1}
        assert row["numeric_normalizations"] == {"native_event_option_only_hit_target_true": 1}
        assert row["source_field_examples"][0]["field"] == "Unproven"
        assert dst.read_bytes() == b"previous verified output"


def verify_atomic():
    with TemporaryDirectory() as work:
        root = Path(work)
        source = root / "inputs"
        source.mkdir()
        first = source / "known.xml"
        first.write_bytes(xml("float", "1.25f"))
        assert full(source, root / "good").returncode == 0
        assert (root / "good" / "known.xml").read_bytes() == compile_xml_bytes(first.read_bytes())
        suspect = source / "other.xml"
        suspect.write_bytes(xml("uint", "-1"))
        old = sha256(suspect.read_bytes()).digest()
        result = full(source, root / "bad")
        assert result.returncode != 0 and "integer_truncated_or_wrapped" in result.stderr
        assert not (root / "bad").exists() and not list(root.glob(".sbf4-batch-*"))
        assert sha256(suspect.read_bytes()).digest() == old


if __name__ == "__main__":
    verify_cases()
    verify_native_event_target_values()
    verify_native_event_duration_values()
    verify_native_action_zero_requires_exact_source()
    verify_native_counter_attack_requires_exact_source()
    verify_native_override_probability_requires_exact_source()
    verify_native_state_start_requires_exact_source()
    verify_native_skill_distance_requires_proven_source()
    verify_native_projectile_speed_requires_exact_source()
    verify_native_projectile_interval_requires_exact_source()
    verify_native_projectile_scale_requires_exact_source()
    verify_native_star_engrave_requires_original_exact_source()
    verify_native_monster_buff_requires_exact_source()
    verify_unsigned_literals()
    verify_interval_catalog_owner()
    verify_refusal_keeps_proven_fields()
    verify_atomic()
    print(f"SBF4 numeric source: {len(CASES)} leaf cases; clean full overlay and atomic rejection verified")
