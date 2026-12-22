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
    ("int64", "9007199254740993.0", "integer_truncated_or_wrapped"),
    ("double", "1 2", "numeric_text_not_fully_consumed"),
    ("float", "", "implicit_empty_number"),
)


def xml(kind, text):
    return f'<Fixture><Value type="{kind}" value="{text}"/></Fixture>'.encode()


def verify_cases():
    for kind, text, expected in CASES:
        raw = xml(kind, text)
        result = compile_xml_bytes(raw)
        review = Counter()
        verify_bytes(raw, result, is_action=False, source_review=review)
        assert review == (Counter({expected: 1}) if expected else Counter()), (kind, text, review)


def full(source, destination):
    args = [sys.executable, str(TOOLS / "compile_sbf4.py"), "--batch", "--all-xml", "--jobs", "1"]
    return subprocess.run([*args, str(source), str(destination)], capture_output=True, text=True)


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
    verify_atomic()
    print(f"SBF4 numeric source: {len(CASES)} leaf cases; clean full overlay and atomic rejection verified")
