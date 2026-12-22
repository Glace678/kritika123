# 【职责】通过真实的单文件/批处理 CLI 检查 SBF4 写入行为。
# 【入口】python tools/tests_p19/sbf4_cli.py；不读取或分发商业游戏文件。
# 【覆盖】窄串、动作类型、失败写入、保护原 XML 及不支持的 Win11 文件。
# 【边界】仅检验自建最小样本，不代表三份原作 XML 已被真机验证。
from pathlib import Path
import struct
import subprocess
import sys
import tempfile

COMPILER = Path(__file__).resolve().parents[2] / "kritika_test/tools/compile_sbf4.py"
SAMPLE = b"""<root><entry type="Apple::Sdb::ActionInfo::State">
<Id type="wstring" value="Walk_Narrow"/><FixedZoom type="wstring" value="true"/>
</entry><AnimationPath/><MeshPaths><item type="resource" value="old.mesh"/></MeshPaths></root>"""


def cli(*args, success=True):
    run = subprocess.run([sys.executable, COMPILER, *args], capture_output=True)
    assert (run.returncode == 0) == success, (run.stdout, run.stderr)


def verify(root):
    data = root / "db"
    action = data / "aCTioN" / "sample.XML"
    action.parent.mkdir(parents=True)
    action.write_bytes(SAMPLE)
    single = root / "one.bin"
    overlay = root / "batch"
    cli(action, single)
    cli("--batch", "--jobs", "1", data, overlay)
    out = single.read_bytes()
    assert out == (overlay / "aCTioN/sample.XML").read_bytes()
    assert struct.unpack_from("<I", out)[0] == 0x000FE126
    assert b"Walk_Narrow\0" in out and "true".encode("utf-16-le") not in out
    assert b"old.mesh" not in out and "old.mesh".encode("utf-16-le") not in out
    cli(action, action, success=False)
    assert action.read_bytes() == SAMPLE
    cli("--batch", data, data / "overlay", success=False)
    action.write_bytes(b"<unclosed>")
    cli(action, single, success=False)
    cli("--batch", data, overlay, success=False)
    assert single.read_bytes() == out and not list(root.rglob(".sbf4-*"))
    action.unlink()
    edge = data / "Stage" / "edge.xml"
    edge.parent.mkdir()
    edge.write_bytes(
        b'<allm><CollisionShape type="Apple::CollisionShape"><Radius type="float" value="0.5"/></CollisionShape>'
        b'<item type="Apple::Sdb::StageInfo"><RecommandMemberNumber type="int" value="4"/>'
        b'<SectorCenterPosition type="bool" value="(1.5,2.5,3.5)"/></item></allm>'
    )
    edge_bin = root / "edge.bin"
    cli(edge, edge_bin)
    eb = edge_bin.read_bytes()
    assert struct.pack("<fff", 1.5, 2.5, 3.5) in eb
    assert eb.count(struct.pack("<II", 497939, 2)) == 1
    edge.unlink()
    known = data / "DBList.xml"
    known.write_bytes(b" " * 32768 + b"<root/>")
    cli("--batch", data, overlay)
    stale = overlay / "DBList.xml"
    assert not stale.exists()
    stale.write_bytes(b"prior")
    cli("--batch", data, overlay, success=False)
    assert stale.read_bytes() == b"prior"


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        verify(Path(tmp))
    print("SBF4: single=batch; narrow string; action override; legacy mesh; atomic failure; plain XML guards OK")
