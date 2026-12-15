# 【模块职责】验证本机双席位练习片段能通过原生训练 CLI 导出、重播，并和正式服务端包对齐。
# 【上游入口与下游输出】输入明确的本地工具、合成席位练习和已核验服务端包，保留逐帧证据与边界。
# 【线程模型与不变量】串行运行，Java 只从规范练习按键重演，不读取客户端检查点或玩家存档。
# 【安全修改指南（供人类与轻量 AI 阅读）】保持重播只读且不接游戏网络，不能用训练席位推断角色权限。
import argparse
import hashlib
import json
import os
from pathlib import Path
import random
import struct
import subprocess
import sys


def sha(path):
    with path.open("rb") as data:
        return hashlib.file_digest(data, "sha256").hexdigest()


def save(path, value):
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, ensure_ascii=False, allow_nan=False)


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def frame_hashes(path):
    data = path.read_bytes()
    if len(data) % 304:
        raise ValueError("partial server sample")
    return [hashlib.sha256(data[i:i + 304]).hexdigest() for i in range(0, len(data), 304)]


def command(argv, name, work, env):
    with (work / (name + ".stdout")).open("x", encoding="utf-8") as out:
        with (work / (name + ".stderr")).open("x", encoding="utf-8") as errors:
            process = subprocess.run(argv, stdout=out, stderr=errors, timeout=90, cwd=work, env=env)
    return process.returncode


def cli(args, operator, source, target):
    return [sys.executable, "-B", str(args.client / "tools/zenith_physics.py"), operator,
            "--library", str(args.library), "--input", str(source), "--output", str(target)]


def player(rng, tick, seat):
    direction = rng.choice((-1, 0, 1))
    rotation = rng.choice((0, 1, 2))
    action = (0, 1, 2, 4, 8)[(tick + seat * 2) % 5]
    horizontal = 2 if direction < 0 else direction
    rtt = rng.choice((0, 16, 149, 150, 151, 2000))
    interpolation = rng.choice((0, 32, 100))
    return horizontal | (rotation << 2) | (action << 4) | (rtt << 8) | (interpolation << 19)


def scenario(seed, ticks, clip, ages):
    rng = random.Random(seed)
    seats = [2 * seed + 17301, 2 * seed + 17302]
    frames = [[player(rng, tick, 0), player(rng, tick, 1)] for tick in range(ticks)]
    final = [list(pair) for pair in frames]
    revisions = []
    for seat, age in enumerate(ages):
        when = ticks - age
        swap = final[when - 1][seat] ^ 16
        revisions.append(dict(after=ticks, tick=when, uid=seats[seat], input=swap))
        final[when - 1][seat] = swap
    spec = dict(frames=frames, uids=seats, corrections=revisions, record=clip, backend="scalar")
    return spec, final


def compare_client_server(args, work, seed, ticks, length, ages, env):
    work.mkdir()
    scene, final = scenario(seed, ticks, length, ages)
    save(work / "session.json", scene)
    wire = struct.Struct("<II")
    with (work / "reference-input.bin").open("xb") as stream:
        stream.write(struct.pack("<QQ", *scene["uids"]))
        for row in final:
            stream.write(wire.pack(*row))
    java = [str(args.jdk / "java"), "-Xms64m", "-Xmx512m", "-XX:ActiveProcessorCount=1",
            "-cp", os.pathsep.join([str(work.parent), str(args.server)]), "PracticeRecordingOracle",
            str(work / "reference-input.bin"), str(work / "server-states.bin")]
    if command(java, "server", work, env) != 0:
        raise ValueError("server replay failed")
    if command(cli(args, "duel", work / "session.json", work / "duel.json"), "duel", work, env) != 0:
        raise ValueError("client duel failed")
    duel = load(work / "duel.json")
    hashes = frame_hashes(work / "server-states.bin")
    if len(hashes) != ticks or duel["sha256_by_tick"] != hashes:
        raise ValueError("corrected client timeline differs from canonical Java")
    archive = duel["archive"]["recent"]
    payload = {"payload": archive["payload"], "backend": "scalar"}
    save(work / "handoff.json", payload)
    if command(cli(args, "replay", work / "handoff.json", work / "replay.json"), "replay", work, env) != 0:
        raise ValueError("client replay failed")
    replay = load(work / "replay.json")
    if replay["sha256_by_tick"] != hashes[-length:] or replay["last"] != duel["last"]:
        raise ValueError("clip does not match timeline")
    if archive["ticks"] != length or archive["last"] != ticks or replay["clip"]["sha256"] != archive["sha256"]:
        raise ValueError("clip metadata changed")
    if replay["input_sha256"] != sha(work / "handoff.json") or duel["input_sha256"] != sha(work / "session.json"):
        raise ValueError("actual CLI inputs not bound")
    return dict(frames=ticks, clip_frames=length, bytes=archive["bytes"], first=archive["first"],
                edits=len(ages), clip=archive["sha256"], snapshot=sha(work / "server-states.bin"),
                server_last=hashes[-1], replay=sha(work / "replay.json"), input=duel["input_sha256"],
                replay_input=replay["input_sha256"], counts=duel["last"]["counts"])


def reject(args, work, env):
    unknown_case, _ = scenario(42, 40, 5, (0,))
    unknown_case["corrections"][0]["uid"] = 99
    old_case, _ = scenario(42, 40, 5, (9,))
    old_case["corrections"][0]["tick"] -= 1
    transfer = load(work / "lively/handoff.json")
    too_short = {"payload": transfer["payload"][:16], "backend": "scalar"}
    controls = (("unbound_seat", "duel", unknown_case), ("expired_edit", "duel", old_case),
                ("truncated_clip", "replay", too_short))
    status = {}
    for name, operator, data in controls:
        source = work / (name + "-input.json")
        target = work / (name + "-result.json")
        save(source, data)
        result = command(cli(args, operator, source, target), name, work, env)
        if result != 2 or target.exists():
            raise ValueError("unexpected outcome for " + name)
        status[name] = dict(exit=result, diagnostics=sha(work / (name + ".stderr")))
    return status


def main():
    parser = argparse.ArgumentParser(description="Independent local practice clip handoff check")
    for field in ("server", "client", "jdk", "library", "output"):
        parser.add_argument("--" + field, type=Path, required=True)
    parser.add_argument("--server-sha256", required=True)
    parser.add_argument("--library-sha256", required=True)
    args = parser.parse_args()
    for field in ("server", "client", "jdk", "library"):
        setattr(args, field, getattr(args, field).resolve(strict=True))
    if sha(args.server) != args.server_sha256 or sha(args.library) != args.library_sha256:
        parser.error("changed provenance")
    args.output.mkdir(mode=0o700)
    work = args.output.resolve(strict=True)
    env = os.environ.copy()
    for name in ("JAVA_TOOL_OPTIONS", "JDK_JAVA_OPTIONS", "_JAVA_OPTIONS", "CLASSPATH"):
        env.pop(name, None)
    oracle = args.client / "tools/zenith_physics_tests/PracticeRecordingOracle.java"
    argv = [str(args.jdk / "javac"), "-J-Xmx512m", "-encoding", "UTF-8", "-cp",
            str(args.server), "-d", str(work), str(oracle)]
    if command(argv, "compile-oracle", work, env) != 0:
        raise ValueError("cannot compile Java oracle")
    cases = {"lively": (32, 341, 127, (9, 0)), "short": (79, 29, 16, (0,)),
             "long": (215, 820, 600, (9, 3))}
    result = {}
    for name, spec in cases.items():
        result[name] = compare_client_server(args, work / name, *spec, env)
    tools = args.client / "tools"
    sources = {name: sha(tools / name) for name in
               ("zenith_physics.py", "zenith_physics_duel.py", "zenith_physics_replay.py")}
    if sha(args.server) != args.server_sha256 or sha(args.library) != args.library_sha256:
        raise ValueError("input changed during execution")
    result = dict(tests=result, sources=sources, oracle=sha(oracle), negatives=reject(args, work, env),
                  jar=args.server_sha256, library=args.library_sha256,
                  scope="offline practice clip interchange only; no accounts, live PK, or game-server entry")
    save(work / "receipt.json", result)


if __name__ == "__main__":
    main()
