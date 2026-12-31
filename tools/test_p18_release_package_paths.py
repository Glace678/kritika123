"""【职责】覆盖自有发行包目录和ZIP重叠时的无写入拒绝，及实际官方依赖/着色器完备打包。
【入口】只使用新隔离输出路径、明确的PSF官方公开运行时与自有着色器夹具，不读取原版游戏。
【不变量】无效路径不会创建目录，正常包成员和UTF-8清单逐项精确，与任何外部存档隔离。
【验证】坏路径运行真实 package 入口；正常路径以实际官方运行时及既有自制安装夹具运行，不冒充着色器编译。
"""
import argparse
import hashlib
import json
from pathlib import Path
import sys
from zipfile import ZipFile

from p18_release.assemble_kit import package


def arguments(folder, archive, python, shaders):
    return argparse.Namespace(directory=folder, output=archive, python=python, shaders=shaders,
                              camera=None, apk=None, movie=None, audio=None, report=None,
                              matrix=None, devices=None, receipts=None)


def invalid_path(root, mode):
    if mode == "archive-inside":
        folder = root / "owned-output"
        archive = folder / "inside.zip"
    elif mode == "folder-inside":
        archive = root / "not-a-directory.zip"
        folder = archive / "child"
    elif mode == "equal":
        folder = archive = root / "same"
    else:
        raise ValueError(mode)
    # Missing dependency is intentional: old code starts writing before rejecting these paths.
    args = arguments(folder, archive, root / "absent-runtime.zip", root / "absent-shaders")
    try:
        package(args)
        raise AssertionError("invalid package paths returned success")
    except ValueError as failure:
        assert "不得重叠" in str(failure), failure
    assert not folder.exists() and not archive.exists(), "invalid paths created a file or directory"
    print("PASS actual package path rejection", mode)


def digest(payload):
    return hashlib.sha256(payload).hexdigest()


def normal(root, python, shaders):
    args = arguments(root / "目录", root / "kit.zip", python, shaders)
    result = package(args)
    manifest_bytes = (args.directory / "SHA256SUMS.json").read_bytes()
    entries = json.loads(manifest_bytes.decode("utf-8"))
    with ZipFile(args.output) as archive:
        assert archive.testzip() is None
        assert archive.read("SHA256SUMS.json") == manifest_bytes
        assert set(archive.namelist()) == set(entries) | {"SHA256SUMS.json"}
        for name, row in entries.items():
            payload = archive.read(name)
            assert len(payload) == row["bytes"] and digest(payload) == row["sha256"]
            assert payload == (args.directory / name).read_bytes()
    assert result["files_including_index"] == len(entries) + 1
    print("PASS actual package entries", len(entries), digest(manifest_bytes))


if __name__ == "__main__":
    mode, output = sys.argv[1:3]
    target = Path(output)
    target.mkdir()
    if mode == "normal":
        normal(target, Path(sys.argv[3]), Path(sys.argv[4]))
    else:
        invalid_path(target, mode)
