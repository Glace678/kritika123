# 【模块职责】用自生成 FE126 网格、骨骼和动画核验本机骨骼工作流。
# 【上游入口与下游输出】接受一个新 GLB 输出路径，调用 tools/p9_skeleton_anim_studio.py 并检查 GLB 内容与散列。
# 【线程模型与不变量】子进程顺序运行；不同代动画须拒绝且不留下假产物，不代表商用样本通过。
# 【安全修改指南（供人类与轻量 AI 阅读）】修改二进制夹具后以 python3 model_viewer_upgrade/p9_test_native.py <私有新GLB> 重跑。
"""Self-contained authorized-format fixture. Not certification of any unknown native asset generation."""

import hashlib
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import kritika_skin_addon as addon

P9 = Path(__file__).resolve().parents[1] / "tools" / "p9_skeleton_anim_studio.py"


def test(dest):
    pack = lambda fmt, *args: struct.pack("<" + fmt, *args)
    digest = lambda blob: hashlib.sha256(blob).hexdigest()
    section = addon.SECTION
    label = "Ribbon".encode("utf-16le")
    mesh = (
        pack("I", addon.MAGIC)
        + bytes(52)
        + pack("I", len(label))
        + label
        + pack("9I", 3, 3, 0, 1, 1, 0, 0, 0, 1)
    )
    mesh += section + pack("3H", 0, 1, 2) + section + pack("9f", 0, 0, 0, 1, 0, 0, 0, 2, 0)
    mesh += section + pack("9f", 0, 0, 1, 0, 0, 1, 0, 0, 1) + section
    for i in (0, 0, 1):
        mesh += pack("4I", addon.SKIN, 1, 0, 1) + section + pack("I", i) + section + pack("f", 1)
    mesh += section + b"owner-fixture"
    bone = pack("5I", addon.MAGIC, 0, 0, 0, 0)
    for i in range(2):
        name = ("Link" + str(i)).encode("utf-16le")
        bone += section + pack("I", len(name)) + name + section
        bone += pack("16f", 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, i, 0, 1) + section + pack("i", i - 1)
    anim = pack("3f", 0, 0.5, 1) + pack("12f", 0, 0, 0, 1, 0, 0, 0.6, -0.8, 0, 0, 0, 1)
    desc = dict(
        role="global",
        matrixOrder="F",
        meshHash=digest(mesh),
        boneHash=digest(bone),
        animation=dict(
            sha256=digest(anim),
            clips=[
                dict(
                    name="swing",
                    tracks=[dict(bone=1, path="rotation", count=3, timeOffset=0, valueOffset=12)],
                )
            ],
        ),
    )
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        paths = [root / ("clip." + x) for x in ("bone", "Mesh", "anim", "json")]
        for p, b in zip(paths, [bone, mesh, anim, json.dumps(desc).encode()]):
            p.write_bytes(b)
        cmd = [sys.executable, str(P9), str(dest), "--native", *map(str, paths)]
        details = json.loads(subprocess.check_output(cmd))
        paths[2].write_bytes(anim[:-1])
        cmd[2] = str(root / "wrong.glb")
        fail = subprocess.run(cmd, capture_output=True)
        assert (
            fail.returncode != 0
            and b"wrong animation generation" in fail.stderr
            and not Path(cmd[2]).exists()
        )
    blob = dest.read_bytes()
    j = json.loads(blob[20 : 20 + struct.unpack_from("<I", blob, 12)[0]])
    assert j["skins"][0]["joints"] == [0, 1] and len(j["animations"][0]["channels"]) == 1
    details.update(
        generated_fe126=True,
        original_native_samples=False,
        glb_bytes=len(blob),
        glb_sha256=digest(blob),
        wrong_generation_refused=True,
    )
    print(json.dumps(details, indent=2))


if __name__ == "__main__":
    test(Path(sys.argv[1]))
