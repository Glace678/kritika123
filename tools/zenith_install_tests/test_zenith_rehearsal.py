"""【模块职责】在独立树执行安装、调用已安装的自有命令、回滚并复核完整字节和目录集。
【上游入口与下游输出】输入同轮自产档位与空白目录；直接执行两个脚本，输出逐轮原始测量。
【线程模型与不变量】只操作进程创建的专用演练树，不读写游戏、原始二进制、资源或玩家数据库。
【安全修改指南（供人类与轻量 AI 阅读）】演练成功不能代替本机原版锚点。禁止移除负对照和计时失败。
"""
import argparse
import hashlib
import json
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import time
import uuid

HERE = Path(__file__).resolve().parent
ENTRY = {"in": "ONE_CLICK_INSTALL_WIN11.ps1", "out": "ONE_CLICK_ROLLBACK_WIN11.ps1"}
PAYLOAD = ("tools/zenith_forge_bounds.py", "config/p9-combat-impact-matrix.json")
LIMIT_NS = 1_000_000_000


def require(test, reason):
    if not test:
        raise ValueError(reason)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def inventory(base):
    records = {}
    for path in sorted(base.rglob("*")):
        name = path.relative_to(base).as_posix()
        require(not path.is_symlink(), "unexpected link")
        if path.is_dir():
            records[name + "/"] = None
        else:
            require(path.is_file(), "unexpected entry")
            records[name] = (path.stat().st_size, sha(path))
    return records


def fixture(root):
    for folder in ("bin32", "Resource", "ser/data"):
        (root / folder).mkdir(parents=True)
    for n in range(22):
        (root / "bin32" / f"synthetic-{n:02}.txt").write_bytes(bytes(range(n + 1)))
    (root / "Resource" / "synthetic.txt").write_bytes(b"isolated resource marker")
    (root / "ser/data" / "synthetic.txt").write_bytes(b"isolated save marker")


def authorized(source, repo):
    lines = []
    for relative in PAYLOAD:
        path = source / relative
        path.parent.mkdir(parents=True)
        shutil.copyfile(repo / relative, path)
        lines.append(f"{sha(path)} {path.stat().st_size} {relative}")
    document = source.parent / "authorized.txt"
    with document.open("xb") as stream:
        stream.write(("\n".join(lines) + "\n").encode("ascii"))
    return sha(document)


def staged(case, repo):
    case.mkdir()
    for name in [*ENTRY.values(), "zenith-rehearsal.ps1"]:
        source = HERE / name
        require(source.read_bytes().startswith(b"\xef\xbb\xbf"), "BOM")
        require(b"\n" not in source.read_bytes().replace(b"\r\n", b""), "line endings")
        shutil.copyfile(source, case / name)
    key = uuid.uuid4().hex
    box = case / ("simulation-" + key)
    box.mkdir()
    (box / "rehearsal.lock").touch(exist_ok=False)
    (box / "rehearsal.txt").write_bytes(key.encode("ascii"))
    fixture(box / "isolated-game")
    return box, key, authorized(box / "ZenithTools", repo)


def invoke(engine, script, key, pin, rejected=None):
    args = [engine, "-NoProfile", "-NonInteractive", "-File", str(script)]
    args.extend(["-Rehearsal", key, "-ManifestSha256", pin])
    child = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    stdout, stderr = child.communicate(timeout=30)
    if rejected:
        require(child.returncode != 0 and rejected.encode() in stderr, (rejected, stderr[-500:]))
    else:
        require(child.returncode == 0 and b"verified. Rehearsal only." in stdout, stderr[-500:])
    return {"pid": child.pid, "exit": child.returncode}


def tool(path, profiles, report):
    subprocess.run([sys.executable, "-IB", str(path), "--profiles", str(profiles), "--output", str(report)],
                   check=True, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, timeout=30)
    return sha(report)


def round_trip(case, engine, profiles, repo, expected):
    box, key, pin = staged(case, repo)
    before = inventory(box)
    game = box / "isolated-game"
    active = game / "ZenithTools"
    origin = inventory(game)
    expected_tree = dict(origin)
    expected_tree.update({k: v for k, v in before.items() if k.startswith("ZenithTools/")})
    enter = invoke(engine, case / ENTRY["in"], key, pin)
    require(inventory(game) == expected_tree and not (box / "ZenithTools").exists(), "install mismatch")
    observed = tool(active / PAYLOAD[0], profiles, case / "calculated.json")
    require(observed == expected and inventory(game) == expected_tree, "tool output or input changed")
    start_ns = time.perf_counter_ns()
    leave = invoke(engine, case / ENTRY["out"], key, pin)
    restored = inventory(box)
    elapsed_ns = time.perf_counter_ns() - start_ns
    require(restored == before and not active.exists(), "residual file or change")
    return dict(install=enter, rollback=leave, manifest=pin, tool_sha256=observed,
                restored_entries=len(restored), rollback_to_verified_ns=elapsed_ns)


def rejected_cases(case, engine, repo):
    box, key, pin = staged(case, repo)
    source = box / "ZenithTools"
    target = box / "isolated-game" / "ZenithTools"
    install = case / ENTRY["in"]
    rollback = case / ENTRY["out"]
    results = {}

    def refused(name, script, digest, reason):
        before = inventory(box)
        results[name] = invoke(engine, script, key, digest, reason)
        require(inventory(box) == before, name)

    refused("wrong_digest", install, "0" * 64, "Manifest digest mismatch")
    refused("empty_rollback", rollback, pin, "No generation in source")
    body = source / PAYLOAD[1]
    data = body.read_bytes()
    body.write_bytes(data[::-1])
    refused("byte_change", install, pin, "Member mismatch")
    body.write_bytes(data)
    invoke(engine, install, key, pin)
    refused("repeated_install", install, pin, "No generation in source")
    (target / "tools" / "unlisted.txt").write_bytes(b"unlisted")
    refused("extra_in_rollback", rollback, pin, "Unexpected member")
    return results


def measure(folder, engine, profiles, repo):
    require(not folder.exists() and folder.parent.resolve() == folder.parent, "use a new dedicated folder")
    folder.mkdir(mode=0o700)
    expected = tool(repo / PAYLOAD[0], profiles, folder / "expected.json")
    runs = [round_trip(folder / f"case-{i}", engine, profiles, repo, expected) for i in range(3)]
    full = all(0 < row["rollback_to_verified_ns"] < LIMIT_NS for row in runs)
    refusals = rejected_cases(folder / "reject", engine, repo)
    version = subprocess.check_output([engine, "-NoProfile", "-NonInteractive", "-Command",
                                       "$PSVersionTable.PSVersion.ToString()"], timeout=15)
    report = dict(system=platform.system(), powershell=version.decode("ascii").strip(),
                  rehearsal=True, original_game_access=False, formal_acceptance=False,
                  runs=runs, refusals=refusals, all_under_one_second=full)
    with (folder / "verification.json").open("x", encoding="utf-8") as file:
        json.dump(report, file, ensure_ascii=False, indent=2)
    return 0 if full else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine", choices=("powershell", "pwsh"), required=True)
    parser.add_argument("--profiles", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    return measure(args.output.absolute(), args.engine, args.profiles.resolve(strict=True), HERE.parents[1])


if __name__ == "__main__":
    raise SystemExit(main())
