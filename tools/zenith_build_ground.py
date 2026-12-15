# 【模块职责】制作私有的 FE126 高度预热分包及地图双摘要清单；不转存商业场景，也不改安装目录。
# 【上游入口与下游输出】直接读授权 exportedmap，按原图哈希去重、编译并回读每个 CHD 槽，为相机提供 ground-key。
# 【线程模型与不变量】源图串行、临时目录独占；仅完整写完并复核后改名，全流程禁止覆盖。
# 【安全修改指南（供人类与轻量 AI 阅读）】先以 stored 跑往返；Linux 可选 lz4。此文件只去掉重新解析地形的热路径，绝非完整场景的替身。

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import tempfile

from p9_map_water_unlocker import Map
from zenith_preload_ground import check, decode, extract, key_for, toolkit


class Builder:
    def __init__(self, directory):
        self.temp = directory
        self.keys = {}
        self.paths = {}
        self.sources = {}

    def add(self, relative, source, packet):
        check(relative not in self.keys, "repeat map path")
        key = key_for(source)
        expected = sha256(packet).hexdigest()
        width, rows, dx, dz = decode(packet, source, expected)[1:]
        if key not in self.paths:
            path = self.temp / (source + ".bin")
            with path.open("xb") as stream:
                stream.write(packet)
            self.paths[key] = path
            self.sources[source] = dict(payload_sha256=expected, grid=[width, rows, dx, dz])
        check(self.sources[source]["payload_sha256"] == expected, "ambiguous map")
        self.keys[relative] = source + ":" + expected

    def finalize(self, directory, codec):
        api = toolkit()
        report = api.stage_pack(self.paths, {}, directory, codec)
        with api.ResourceCache(directory) as cache:
            for source, item in self.sources.items():
                data = cache.read(key_for(source))
                decode(data, source, item["payload_sha256"])
        report.update(keys=self.keys, catalog=self.sources, scope="height-only: excludes objects and water fields")
        with (directory / "ground.json").open("x", encoding="utf-8") as stream:
            json.dump(report, stream, ensure_ascii=True, sort_keys=True, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        return report


def compile_sources(output, codec, sources):
    check(not output.exists() and not output.is_symlink(), "cache already present")
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        work = Path(tmp)
        target = work / "verified"
        builder = Builder(work)
        for relative, source, packet in sources:
            builder.add(relative, source, packet)
        report = builder.finalize(target, codec)
        check(not output.exists() and not output.is_symlink(), "cache appeared during build")
        target.rename(output)
    return report


def originals(folder):
    count = 0
    for path in sorted(folder.rglob("*")):
        if path.suffix.lower() != ".exportedmap":
            continue
        count += 1
        check(count <= 20000 and path.resolve().is_relative_to(folder), "outside map set")
        check(path.is_file() and not path.is_symlink(), "regular source required")
        check(0 < path.stat().st_size <= 256 * 1024 * 1024, "map size")
        model = Map(path.read_bytes())
        yield path.relative_to(folder).as_posix(), model.sha, extract(model)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--maps", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--codec", choices=("stored", "lz4"), default="stored")
    args = parser.parse_args()
    folder = args.maps.resolve(strict=True)
    check(folder.is_dir() and not args.output.resolve().is_relative_to(folder), "require separate output")
    report = compile_sources(args.output, args.codec, originals(folder))
    print(json.dumps(dict(paths=len(report["keys"]), verified=report["verified"], bytes=report["block_bytes"])))


if __name__ == "__main__":
    main()
