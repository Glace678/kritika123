# 【模块职责】以真实 Android SDK 编译 View，在独立 Java 进程重演五指、授权地形落点和双端练习时间轴。
# 【上游入口与下游输出】输入已验证 Android API 文件、地图选件、自建库和 Java 源码；输出私有原始样本及审核回执。
# 【线程模型与不变量】串行进程，JVM 受限 512 MiB；不运行 SDK 占位实现，不把重演当成设备触摸。
# 【安全修改指南（供人类与轻量 AI 阅读）】地形、伸手可达性、技能判定与设备硬件要独立报告；缺失平台不得记作通过。
import argparse
import hashlib
import json
import os
from pathlib import Path
import statistics
import struct
import sys
import zipfile

from verify import ROOT, invoke, sha, write

sys.path.insert(0, str(ROOT / "tools"))
from p9_map_water_unlocker import Map
from zenith_physics import bind
from zenith_physics_duel import BACKENDS, SIZE, configure, decode, duel


CODE = ROOT / "cross_platform_runtimes/android/input/src"
COUNT = 50000
CLASS = "org.jfzr.touch."
JAR = "d20853d289a5161d9cf1c1268d7923076487d4fa68c970b0733e2d5a0ccfc3c5"


def require(value, label):
    if not value:
        raise ValueError(label)


def read_grid(path):
    found = []
    with path.open("rb") as stream:
        for line in stream:
            if not line.endswith(b"\n") or b"RgEvent_Training05.exportedmap" not in line:
                continue
            item = json.loads(line)
            if item.get("kind") == "terrain" and item.get("original") == "maps/RgEvent_Training05.exportedmap":
                found.append(item)
    require(len(found) == 1, "one training terrain required")
    info = found[0]
    source = path.parent / info["original"]
    model = Map(source.read_bytes())
    require(model.sha == info["sha256"], "map hash")
    width, height, dx, dz, base = model.terrain()
    require(dx == dz and info["grid"] == [width, height, dx, dz], "grid mismatch")
    raw = b"".join(model.body[i:i + 4] for i in range(base + 36, base + 36 * (width * height + 1), 36))
    digest = hashlib.sha256(raw).hexdigest()
    require(info["local"] == f"heights/{digest}.f32" and digest == info["height_sha256"], "wrong height file")
    grid = path.parent / info["local"]
    require(not grid.is_symlink() and grid.read_bytes() == raw, "raw height bytes")
    meta = dict(map_sha256=model.sha, height_sha256=digest, grid=info["grid"], vertices=width * height)
    return [grid, width, height, dx], meta


def sources(options):
    server = options.server / "server-source/src/main/java/org/jfzr/pvp/arena"
    room = [server / name for name in ("DuelFrame.java", "DuelTimeline.java", "DuelMotion.java")]
    tools = ("p9_map_water_unlocker.py", "zenith_physics_duel.py", "zenith_physics.py")
    repo = [ROOT / "tools" / n for n in tools]
    repo.append(ROOT / "tools/zenith_physics_camera.py")
    owned = [*CODE.rglob("*.java"), *repo, Path(__file__), Path(__file__).with_name("verify.py")]
    provenance = {str(p.relative_to(ROOT)): sha(p) for p in owned}
    provenance.update({p.name: sha(p) for p in room})
    return room, provenance


def build(options, room):
    output = options.output
    require(sha(options.android) == JAR, "unexpected SDK digest")
    with zipfile.ZipFile(options.android) as sdk:
        require(not sdk.testzip() and "android/view/MotionEvent.class" in sdk.namelist(), "bad Android SDK")
    compiler = ["javac", "-J-Xmx512m", f"-J-Djava.io.tmpdir={output / 'tmp'}", "-encoding", "UTF-8"]
    compiler += ["-Xlint:all,-options", "-Werror"]
    core = sorted((CODE / "main").rglob("*.java"))
    android = sorted((CODE / "android").rglob("*.java"))
    tests = sorted((CODE / "test").rglob("*.java"))
    platform = output / "platform"
    classes = output / "classes"
    platform.mkdir()
    classes.mkdir()
    target = ["-source", "8", "-target", "8", "-bootclasspath", options.android, "-d", platform]
    invoke(output, [*compiler, *target, *core, *android], "android-api28")
    entry = ["javap", "-J-Xmx512m", "-p", "-c", "-classpath", platform, CLASS + "ZenithTouchView"]
    bytecode = invoke(output, entry, "android-entry")
    require("onTouchEvent(android.view.MotionEvent)" in bytecode, "missing event method")
    require(bytecode.count("TouchController.dispatch:") == 2, "history or current dispatch not wired")
    invoke(output, [*compiler, "--release", 8, "-d", classes, *core], "core-release8")
    extra = ["--release", 21, "-cp", classes, "-d", classes]
    invoke(output, [*compiler, *extra, *room, *tests], "java-tests")
    hashes = {str(p.relative_to(platform)): sha(p) for p in platform.rglob("*.class")}
    return dict(android_jar=JAR, api=28, platform_classes=hashes, actual_device=False, android_runtime=False)


def verify_streams(path, row):
    blob = path.read_bytes()
    require(len(blob) == COUNT * 24, "partial touch stream")
    frames = 0
    commands = 0
    last = 0
    for ordinal, values in enumerate(struct.iter_unpack("<4IQ", blob), 1):
        seed, next_frame, next_command, previews, signature = values
        require(previews == seed == ordinal, "touch seed or preview mismatch")
        require(next_frame > frames and next_command > commands, "missing seed events")
        frames = next_frame
        commands = next_command
        last = signature
    require(frames == row["frames"] and commands == row["commands"], "inconsistent touch totals")
    require(last == int(row["signature"], 16), "last touch signature changed")
    return hashlib.sha256(blob).hexdigest()


def sample(output, terrain, index):
    trace = output / f"streams-{index}.bin"
    durations = output / f"sample-{index}.le64"
    cmd = ["java", "-Xmx512m", "-cp", output / "classes", CLASS + "TouchReplay", *terrain, durations, COUNT, trace]
    row = json.loads(invoke(output, cmd, f"touch-{index}"))
    row["stream_sha256"] = verify_streams(trace, row)
    raw = [x for x, in struct.iter_unpack("<q", durations.read_bytes())]
    require(len(raw) == COUNT and min(raw) >= 0 and max(raw) > 0, "bad raw timing")
    require(row["streams"] == row["previews"] == row["repurposed"] == COUNT, "incomplete streams")
    require(row["stages"] == 3 * COUNT and row["controls"] >= 19, "stages or controls missing")
    require(row["aimed"] == int(3.7 * COUNT) and row["commands"] == int(5.7 * COUNT), "commands lost")
    require(row["max_error"] < 1.e-10, "inconsistent ground")
    values = sorted(raw)
    quantiles = {str(n): values[(len(raw) * n - 1) // 100] for n in (50, 95, 99, 100)}
    pid = row.pop("pid")
    return row, dict(pid=pid, samples_ns=raw, percentiles_ns=quantiles, below_clock_resolution=raw.count(0))


def reproduce(output, terrain):
    tests = [sample(output, terrain, index) for index in range(3)]
    rows, timings = zip(*tests, strict=True)
    require(len({r["pid"] for r in timings}) == 3, "same JVM")
    require(rows[0] == rows[1] == rows[2], "touch reproduction mismatch")
    combined = {}
    for p in ("50", "95", "99", "100"):
        values = [item["percentiles_ns"][p] for item in timings]
        combined[p] = [min(values), statistics.median(values), max(values)]
    write(output / "timings.json", dict(touch=timings))
    return dict(streams=rows[0], timings_ns=combined, timing_scope="one MOVE with five contacts, dispatch only")


def replay_room(options, terrain):
    output = options.output
    inputs = output / "words.le32"
    states = output / "duel.bin"
    cmd = ["java", "-Xmx512m", "-cp", output / "classes", CLASS + "TouchDuel", *terrain, inputs, states]
    result = json.loads(invoke(output, cmd, "duel"))
    words = [list(pair) for pair in struct.iter_unpack("<II", inputs.read_bytes())]
    raw = states.read_bytes()
    require(len(words) == 1000 and len(raw) == len(words) * SIZE, "incomplete duel")
    oracle = []
    for i, pair in enumerate(words):
        frame = raw[i * SIZE:(i + 1) * SIZE]
        seen = decode(frame)
        require(seen["tick"] == i + 1, "wrong tick")
        require([actor["uid"] for actor in seen["actors"]] == [311, 721], "seat mismatch")
        require([actor["fields"]["word"] for actor in seen["actors"]] == pair, "wrong input")
        oracle.append(hashlib.sha256(frame).hexdigest())
    api = bind(options.library)
    configure(api.library)
    checked = []
    for mode, backend in enumerate(BACKENDS):
        if not api.library.kpu_duel_backends() & (1 << mode):
            continue
        snapshot = duel(api, dict(frames=words, uids=[311, 721], backend=backend))
        require(snapshot["sha256_by_tick"] == oracle, "native replay disagreement")
        checked.append(backend)
    require("scalar" in checked and result["accepted"] > 0 and result["advanced"] > 0, "no room interaction")
    result.update(backends=checked, words_sha256=sha(inputs), frames_sha256=sha(states), counts=seen["counts"])
    return result


def mesh_samples(options, terrain):
    import ctypes as ct

    from zenith_physics_camera import Geometry, Probe, Triplet, configure as camera_api

    source, width, height, spacing = terrain
    output = options.output
    path = output / "surface.le64"
    command = ["java", "-Xmx512m", "-cp", output / "classes", CLASS + "TouchMesh", *terrain, path]
    invoke(output, command, "mesh-grid")
    values = [item for item, in struct.iter_unpack("<d", path.read_bytes())]
    require(len(values) == (width - 1) * (height - 1) * 2, "partial height field")
    samples = (ct.c_float * (width * height)).from_buffer_copy(source.read_bytes())
    field = Geometry(None, None, 0, 0, samples, width, height, spacing, spacing)
    native = bind(options.library).library
    camera_api(native)
    room = native.kpu_camera_create(field)
    require(room, "terrain unavailable")
    probe = Probe()
    peak = 0.
    differences = 0
    low = min(samples) - 2.
    high = max(samples) + 2.
    try:
        for index, expected in enumerate(values):
            z, x = divmod(index // 2, width - 1)
            dx, dz = (.75, .875) if index % 2 else (.25, .125)
            u = (x + dx) * spacing
            v = (z + dz) * spacing
            start, end = Triplet(u, high, v), Triplet(u, low, v)
            require(native.kpu_camera_cast(room, start, end, 0., probe) == 1, "camera ray missing")
            peak = max(peak, abs(expected - high - (low - high) * probe.fraction))
            a = z * width + x
            first = samples[a] * (1 - dx) + samples[a + 1] * dx
            second = samples[a + width] * (1 - dx) + samples[a + width + 1] * dx
            differences += abs(expected - (first * (1 - dz) + second * dz)) > 1.e-10
    finally:
        native.kpu_camera_release(room)
    require(peak < 1.e-10 and differences > 0, "wrong height profile")
    return dict(
        triangles=len(values), max_error=peak, different_from_bilinear=differences, samples_sha256=sha(path),
    )


def verify(options):
    output = options.output
    output.mkdir(parents=True, mode=0o700)
    (output / "tmp").mkdir()
    os.environ.update(TMPDIR=str(output / "tmp"), PYTHONDONTWRITEBYTECODE="1")
    room, fingerprints = sources(options)
    terrain, identity = read_grid(options.selection)
    platform = build(options, room)
    result = reproduce(output, terrain)
    result["camera_mesh"] = mesh_samples(options, terrain)
    duel_result = replay_room(options, terrain)
    require(fingerprints == sources(options)[1], "sources changed during test")
    errors = dict(nonfinite=0, uid_drift=0, positive_cycles=0, rollback_divergence=0, assertions_failed=0)
    exclusions = ["positive_cycles: no currency transfer", "rollback_divergence: no correction requested"]
    case = dict(
        runs=COUNT, seeds=list(range(1, COUNT + 1)), errors=errors, not_applicable=exclusions,
        scope="five simultaneous contacts and indexed replay, every stream independently asserted",
    )
    write(output / "properties.json", dict(touch=case))
    result.update(sources=fingerprints, terrain=identity, platform=platform, duel=duel_result)
    result.update(library_sha256=sha(options.library), touch_hardware=False, profession_routes=False)
    write(output / "receipt.json", result)
    print(json.dumps({key: result[key] for key in ("streams", "timings_ns", "duel")}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for key in ("output", "server", "library", "selection", "android"):
        parser.add_argument("--" + key, type=Path, required=True)
    args = parser.parse_args()
    for key, path in vars(args).items():
        setattr(args, key, path.resolve())
    verify(args)
