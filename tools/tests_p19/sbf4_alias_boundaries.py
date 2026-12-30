# 【职责】从正式编译CLI和独立读回入口验证空链接、目录链接与转向二进制不能误通过。
# 【输入输出】独立新建合成XML与本地链接；不接触实际游戏源或已交付文件。
# 【不变量】无效源/输出/收据链接不出版新代，明文索引不被别名覆盖。
# 【运行】作为既有sbf4_cli回归的一部分；可单独传具体失败场景。
from pathlib import Path
import json
import subprocess
import sys
import tempfile

from sbf4_cli import COMPILER, cli

CASES = ("receipt", "output", "source", "plain", "extra", "compiled", "hot-plain")


def link(path, target, directory=False):
    try:
        path.symlink_to(target, target_is_directory=directory)
        return True
    except OSError as failure:
        print("SKIP symlink unavailable in this isolated runtime:", failure)
        return False


def new_batch_paths(source, overlay, receipt, missing, mode):
    alias = {"receipt": receipt, "output": overlay, "source": source / "absent.xml"}[mode]
    if not link(alias, missing, directory=mode == "output"):
        return False
    cli("--batch", "--all-xml", "--receipt", receipt, source, overlay, success=False)
    assert alias.is_symlink() and not missing.exists()
    assert not overlay.exists()
    return True


def existing_overlay(source, overlay, missing, mode):
    cli("--batch", "--all-xml", source, overlay)
    if mode in ("plain", "hot-plain"):
        (source / "DBList.xml").write_bytes(b"<index/>")
        alias = overlay / "DBList.xml"
    elif mode == "compiled":
        alias = overlay / "valid.xml"
        missing = overlay.parent / "real-output.sbf"
        alias.rename(missing)
    else:
        alias = overlay / "unexpected.xml"
    if not link(alias, missing):
        return False
    if mode == "hot-plain":
        cli("--batch", source, overlay, success=False)
    else:
        verifier = COMPILER.with_name("sbf4_roundtrip_verify.py")
        result = subprocess.run([sys.executable, verifier, source, overlay],
                                capture_output=True, text=True, encoding="utf-8")
        assert result.returncode != 0, (result.stdout, result.stderr)
        errors = json.loads(result.stdout)["errors"]
        expected = {"plain": "plain XML must remain active: DBList.xml",
                    "extra": "unexpected overlay XML: unexpected.xml",
                    "compiled": "overlay path is redirected: valid.xml"}[mode]
        assert errors == [expected], errors
    assert alias.is_symlink()
    return True


def one(root, mode):
    area = root / ("alias-" + mode)
    area.mkdir()
    source = area / "source"
    source.mkdir()
    xml = source / "valid.xml"
    original = b"<root><v type='int' value='2'/></root>"
    xml.write_bytes(original)
    overlay, receipt, missing = area / "overlay", area / "receipt.json", area / "absent"
    if mode in ("receipt", "output", "source"):
        verified = new_batch_paths(source, overlay, receipt, missing, mode)
    else:
        verified = existing_overlay(source, overlay, missing, mode)
    assert xml.read_bytes() == original
    if verified:
        print("PASS actual SBF4 alias boundary", mode)


def verify_aliases(root):
    for mode in CASES:
        one(root, mode)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as temp:
        if len(sys.argv) == 2:
            one(Path(temp), sys.argv[1])
        else:
            verify_aliases(Path(temp))
