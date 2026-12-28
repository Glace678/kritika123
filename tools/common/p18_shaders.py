"""【模块职责】把项目已有的赛璐璐、空间和阴影 HLSL 烘焙成 DXIL、SPIR-V 与 MSL 源码。
【上游入口与下游输出】固定源码和入口，显式的本机编译器；成功后才发布新资源目录与摘要。
【线程模型与不变量】顺序执行，不占用 GPU、不改驱动、不运行任何用户提供的着色器或命令。
【安全修改指南】MSL 生成不等同苹果编译/签名/实机通过，DXIL 生成也不是 Windows 帧率结果。
"""
from contextlib import contextmanager
import json
import hashlib
from pathlib import Path
import shutil
import subprocess
import tempfile

from . import p18_files

ROOT = Path(__file__).resolve().parents[2]
PASSES = {
    "cel": ("cel_pixels.hlsl", "CelMain"), "film": ("cel_pixels.hlsl", "FilmMain"),
    "shadow": ("shadow_pixels.hlsl", "ShadowMain"), "tensor": ("spatial_pixels.hlsl", "TensorMain"),
    "spatial": ("spatial_pixels.hlsl", "SpatialMain"),
    "froxel-inject": ("froxel_godrays.hlsl", "FroxelInject"),
    "froxel-resolve": ("froxel_godrays.hlsl", "FroxelResolve"),
    "sixway-shade": ("six_way_vfx.hlsl", "SixWayShade"),
    "sixway-resolve": ("six_way_vfx.hlsl", "SixWayResolve"),
    "radiance-interval": ("radiance_cascades.hlsl", "RadianceCascade"),
    "radiance-collapse": ("radiance_cascades.hlsl", "RadianceCollapse"),
}
INDEX = "P18_ASSETS.json"


@contextmanager
def new_stage(output):
    output = output.absolute()
    if output.exists() or output.is_symlink():
        raise ValueError("refusing to replace the output: " + str(output))
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent, prefix=".p18-stage-") as temp:
        stage = Path(temp) / "assets"
        stage.mkdir()
        yield stage
        if output.exists():
            raise ValueError("the output appeared while building")
        stage.rename(output)


def compiler(value, name):
    path = shutil.which(value or name)
    if path is None:
        raise ValueError("required compiler not found: " + name)
    return str(Path(path).resolve())


def command(args):
    process = subprocess.run(args, capture_output=True, text=True, timeout=35)
    if process.returncode:
        raise ValueError("shader compilation failed: " + (process.stderr or process.stdout).strip()[:700])


def bake_one(stage, tools, name, src, entry):
    dxc, validate, cross = tools
    source = ROOT / "zenith" / "optics" / src
    dx = stage / (name + ".dxil")
    sp = stage / (name + ".spv")
    ms = stage / (name + ".msl")
    flags = [dxc, "-T", "ps_6_0", "-E", entry, "-I", str(source.parent)]
    command(flags + ["-Fo", str(dx), str(source)])
    command(flags + ["-spirv", "-fspv-target-env=vulkan1.1", "-Fo", str(sp), str(source)])
    command([validate, "--target-env", "vulkan1.1", str(sp)])
    command([cross, str(sp), "--msl", "--output", str(ms)])
    if dx.read_bytes()[:4] != b"DXBC" or sp.read_bytes()[:4] != b"\x03\x02\x23\x07":
        raise ValueError("compiler returned a different container format")
    if "#include <metal_stdlib>" not in ms.read_text(encoding="utf-8"):
        raise ValueError("missing MSL source")
    return [dx, sp, ms]


def index(stage, produced, kind):
    files = []
    for p in sorted(produced):
        key = p.relative_to(stage).as_posix()
        files.append({"path": key, "bytes": p.stat().st_size, "sha256": p18_files.digest(p)})
    doc = {"format": "KRITIKA-P18-ASSETS-1", "kind": kind, "files": files}
    name = stage / INDEX
    name.write_text(json.dumps(doc, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    return {"files": len(files), "manifest_sha256": p18_files.digest(name)}


def bake(output, dxc=None, spirv_val=None, spirv_cross=None):
    tools = (compiler(dxc, "dxc"), compiler(spirv_val, "spirv-val"), compiler(spirv_cross, "spirv-cross"))
    with new_stage(output) as stage:
        folder = stage / "shaders"
        folder.mkdir()
        produced = []
        for name, (src, entry) in PASSES.items():
            produced.extend(bake_one(folder, tools, name, src, entry))
        report = index(stage, produced, "authored-shader-outputs")
    return dict(report, output=str(output), target="DXIL; validated SPIR-V Vulkan 1.1; MSL source only")


def install_package(game_root, package, expected, backups, apply=False):
    package = package.resolve(strict=True)
    manifest = package / INDEX
    if p18_files.linklike(manifest) or not manifest.is_file():
        raise ValueError("provide an ordinary Phase 18 asset manifest")
    if manifest.stat().st_size > 256 * 1024:
        raise ValueError("asset manifest is too large")
    raw = manifest.read_bytes()
    if len(raw) > 256 * 1024 or hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError("provide the independently confirmed Phase 18 manifest SHA-256")
    meta = json.loads(raw.decode("utf-8"))
    if meta["format"] != "KRITIKA-P18-ASSETS-1":
        raise ValueError("not a Phase 18 asset package")
    if not 0 < len(meta["files"]) <= 96:
        raise ValueError("unexpected package size")
    sources = validated_assets(package, meta)
    approved = {"kritika_test/p18_assets/" + row["path"]: row["sha256"] for row in meta["files"]}
    result = p18_files.install(game_root, backups, sources, apply, expected_sources=approved)
    return dict(result, kind=meta["kind"], game_process_launched=False)


def validated_assets(package, meta):
    allowed = {"shaders/" + n + "." + ext for n in PASSES for ext in ("dxil", "spv", "msl")}
    if meta["kind"] in {"stock-resource-workset", "stock-faithful-catalog-v2"}:
        from .p18_stock_assets import permitted_stock

        allowed = permitted_stock(complete=meta["kind"] == "stock-faithful-catalog-v2")
    elif meta["kind"] != "authored-shader-outputs":
        raise ValueError("unsupported data-only package kind")
    sources = {}
    for row in meta["files"]:
        key = row["path"]
        if key not in allowed or key in sources:
            raise ValueError("unexpected or repeated asset in manifest")
        path = package / key
        if path.resolve() != path or not path.is_file() or path.stat().st_size != row["bytes"]:
            raise ValueError("asset path or length changed: " + key)
        if p18_files.digest(path) != row["sha256"]:
            raise ValueError("asset checksum changed: " + key)
        sources[key] = path
    if meta["kind"] == "stock-faithful-catalog-v2" and set(sources) != allowed:
        raise ValueError("full original registry, action source, eight stock tables and index are required")
    return {"kritika_test/p18_assets/" + key: path for key, path in sources.items()}
