# 【职责】从正式编译CLI和独立读回入口验证空链接、目录链接与转向二进制不能误通过。
# 【输入输出】独立新建合成XML与本地链接；不接触实际游戏源或已交付文件。
# 【不变量】无效源/输出/收据链接不出版新代，明文索引不被别名覆盖。
# 【运行】作为既有sbf4_cli回归的一部分；可单独传具体失败场景。
from pathlib import Path
import json
import subprocess
import sys
import tempfile
from unittest.mock import patch

from sbf4_cli import COMPILER, cli

CASES = ("receipt", "output", "source", "plain", "extra", "compiled", "hot-plain")
REDIRECT_CASES = ("single-existing", "single-dangling", "single-parent", "source-outside", "plain-outside",
                  "verify-root", "verify-parent", "verify-single", "verify-source-outside", "verify-plain-outside")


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


def reject_verifier(source, output):
    verifier = COMPILER.with_name("sbf4_roundtrip_verify.py")
    result = subprocess.run([sys.executable, verifier, source, output], capture_output=True)
    assert result.returncode != 0, (result.stdout, result.stderr)


def single_redirect(area, xml, mode):
    outside = area / "unselected"
    outside.mkdir()
    alias, target = area / "alias.bin", outside / "target.bin"
    if mode == "single-parent":
        alias = area / "redirected"
        if not link(alias, outside, directory=True):
            return False
        cli(xml, alias / target.name, success=False)
        assert alias.is_symlink() and not target.exists()
        return True
    if mode == "single-existing":
        target.write_bytes(b"separate original output")
    if not link(alias, target):
        return False
    cli(xml, alias, success=False)
    assert alias.is_symlink()
    if mode == "single-existing":
        assert target.read_bytes() == b"separate original output"
    else:
        assert not target.exists()
    return True


def outside_source(area, source, overlay, receipt, mode):
    target = area / "unselected.xml"
    plain = mode.endswith("plain-outside")
    target.write_bytes(b"<index/>" if plain else b"<root><v type='int' value='7'/></root>")
    before = target.read_bytes()
    alias = source / ("DBList.xml" if plain else "outside.xml")
    if mode.startswith("verify-"):
        cli("--batch", "--all-xml", source, overlay)
        if not plain:
            cli(target, overlay / alias.name)
        if not link(alias, target):
            return False
        reject_verifier(source, overlay)
    else:
        if not link(alias, target):
            return False
        cli("--batch", "--all-xml", "--receipt", receipt, source, overlay, success=False)
        assert not overlay.exists()
        record = json.loads(receipt.read_text("utf-8"))
        entries = {row["path"]: row for row in record["entries"]}
        assert entries[alias.name]["status"] == "failed"
        assert "escapes the database directory" in entries[alias.name]["reason"]
    assert alias.is_symlink() and target.read_bytes() == before
    return True


def verifier_redirect(area, source, xml, overlay, mode):
    if mode == "verify-parent":
        nested = source / "nested"
        nested.mkdir()
        xml.rename(nested / xml.name)
        cli("--batch", "--all-xml", source, overlay)
        target = area / "separate-nested"
        alias = overlay / nested.name
        alias.rename(target)
        if not link(alias, target, directory=True):
            return False
        reject_verifier(source, overlay)
    else:
        cli("--batch", "--all-xml", source, overlay)
        alias = area / "redirected"
        target = overlay if mode == "verify-root" else overlay / xml.name
        if not link(alias, target, directory=mode == "verify-root"):
            return False
        reject_verifier(source if mode == "verify-root" else xml, alias)
    assert alias.is_symlink() and target.exists()
    return True

def run_case(area, source, xml, overlay, receipt, missing, mode):
    if mode.startswith("single-"):
        return single_redirect(area, xml, mode)
    if mode.endswith("-outside"):
        return outside_source(area, source, overlay, receipt, mode)
    if mode.startswith("verify-"):
        return verifier_redirect(area, source, xml, overlay, mode)
    if mode in ("receipt", "output", "source"):
        return new_batch_paths(source, overlay, receipt, missing, mode)
    return existing_overlay(source, overlay, missing, mode)


def one(root, mode):
    area = root / ("alias-" + mode)
    area.mkdir()
    source = area / "source"
    source.mkdir()
    xml = source / "valid.xml"
    original = b"<root><v type='int' value='2'/></root>"
    xml.write_bytes(original)
    overlay, receipt, missing = area / "overlay", area / "receipt.json", area / "absent"
    verified = run_case(area, source, xml, overlay, receipt, missing, mode)
    original_path = source / "nested" / xml.name if mode == "verify-parent" else xml
    assert original_path.read_bytes() == original
    if verified:
        print("PASS actual SBF4 alias boundary", mode)


def staged_parent_setup(root):
    sys.path.insert(0, str(COMPILER.parent))
    import compile_sbf4 as compiler

    source, output = root / "parent-source", root / "parent-overlay"
    folder = source / "Action" / "Object" / "OneSector"
    folder.mkdir(parents=True)
    for i in range(4):
        (folder / f"sample-{i}.xml").write_bytes(b"<r><v type='int' value='2'/></r>")
    ordinary_jobs = compiler.run_jobs

    def checked(job, jobs, workers, **options):
        assert all(target.parent.is_dir() for _, target in jobs), "private stage parents not ready"
        return ordinary_jobs(job, jobs, workers, **options)

    with patch.object(compiler, "run_jobs", checked):
        assert compiler.run_batch(source, output, 2, True) == 0
    assert len(list(output.rglob("*.xml"))) == 4
    print("SBF4 private stage parents exist before real two-worker dispatch")


def rejected_large_field_keeps_published_file(root):
    """Even a late semantic error must close the Windows mapped file before cleanup."""
    import struct
    sys.path.insert(0, str(COMPILER.parent))
    from compile_sbf4 import write_and_verify
    from sbf4_roundtrip_verify import Cursor, InvalidSbf4, check_string

    final = root / "last-good.b"
    final.write_bytes(b"previous")
    text = b"x" * (1024 * 1024) + bytes(1)
    field = bytearray(struct.pack("<I", len(text)) + text)

    def read_field(persisted):
        check_string(Cursor(persisted, 0, len(persisted)), "string", "other")

    try:
        write_and_verify(final, field, read_field)
    except InvalidSbf4 as error:
        assert "string payload differs" in str(error)
    else:
        raise AssertionError("the independently read string should not match")
    assert final.read_bytes() == b"previous"
    assert not list(root.glob(".sbf4-*"))


def verify_aliases(root):
    rejected_large_field_keeps_published_file(root)
    staged_parent_setup(root)
    for mode in (*CASES, *REDIRECT_CASES):
        one(root, mode)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as temp:
        if sys.argv[1:] == ["--mapped-error"]:
            rejected_large_field_keeps_published_file(Path(temp))
        elif sys.argv[1:] == ["--staging-parents"]:
            staged_parent_setup(Path(temp))
        elif len(sys.argv) == 2:
            one(Path(temp), sys.argv[1])
        else:
            verify_aliases(Path(temp))
