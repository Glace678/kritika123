"""【模块职责】用同一批静态表边界样本核对 Java 实际玩家伤害、Lua 5.1 面板镜像与独立 Python 数值。
【上游入口与下游输出】从 verify-overlay-parity.py --zenith-impact 调用；输出三轮原始逐击记录、摘要和输入散列。
【线程模型与不变量】单次只启一个 JVM 或解释器，每轮创建独立目录，不读角色库；各轮随机种子不重复。
【安全修改指南（供人类与轻量 AI 阅读）】使用已构建的服务端 JAR 与未经修改的资源目录。此专项不替代旧校验。
"""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import random
import re
import subprocess

HERE = Path(__file__).resolve().parent
MIRROR = HERE.parent / "Resource/Common/Script/Formula/ZenithImpact.lua"
SCRIPT = HERE / "zenith_impact_rows.lua"
CLASS = "org.jfzr.combat.ZenithImpactProbe"
ROWS = 10000
BOUNDARY_ROWS = 24
METRICS = ("power", "skill", "defense", "criticalScale", "element", "tactical", "chance", "criticalLimit")


def require(result, reason):
    if not result:
        raise ValueError(reason)


def digest(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def table_values(path):
    text = path.read_text(encoding="latin1")
    found = re.findall(r"^([A-Za-z_0-9]+)(?:\[(\d+)\])?\s*=\s*([-+.0-9]+);", text, re.MULTILINE)
    result = {}
    for name, index, raw in found:
        key = (name, index)
        require(key not in result, "duplicate numeric table row")
        result[key] = float(raw)
    return result


def scale(table, key, level):
    required = table[("Required" + key + "List", str(level))]
    fields = ("BaseProbability", "DeltaPerValueDiff", "Min", "Max")
    values = [table[(key + "_" + suffix, "")] for suffix in fields]
    require(required > 0 and values[2] <= values[3], "invalid rating curve")
    return [required] + values


def sample(seed, data):
    draw = random.Random(seed)
    level = 1 + seed % 70
    target = draw.choice((1, 15, 45, 60, 70, draw.randint(1, 70)))
    armor = data[("RequiredArmorList", str(level))]
    cr = scale(data, "CriticalRating", target)
    ev = scale(data, "EvadeCriticalRating", level)
    bonus = [0, 0.65, 0.6500000000000001, 0.6499999999999999, 0.90, 1, 1e5, draw.random()][seed % 8]
    rating = 0
    evade = 0
    if seed % 3 == 0:
        rating = draw.uniform(0, 12 * cr[0])
        evade = draw.uniform(0, 2 * ev[0])
    base = draw.randint(1, 180000)
    physical = draw.choice((0, draw.randint(1, 100000)))
    magical = draw.choice((0, draw.randint(1, 100000)))
    gain = draw.uniform(0, 1.8)
    skill = draw.choice((0.125, 1, 18.5, draw.uniform(0.05, 30)))
    defense = draw.choice((0, 1, 1e8, 450 + 38 * level + 1.45 * level * level, draw.random() * 999999))
    penetration = draw.choice((0, armor, 1e9, draw.random() * 99999))
    critical_draw = draw.choice((0, 1, 0.65, 0.9, draw.random()))
    values = [seed, level, target, base, physical, magical, gain, draw.randint(0, 5000), draw.random(),
              draw.randint(0, 2000), skill, defense, penetration, rating, evade, bonus,
              draw.choice((1.5, 2.65, draw.uniform(1.5, 12))), draw.random(), draw.randint(0, 400),
              draw.randint(0, 400), draw.randrange(64), critical_draw, draw.randrange(3),
              draw.randint(0, 600), draw.randint(0, 600), armor]
    return values + cr + ev


def boundary_sample(seed, number, data):
    row = sample(seed, data)
    category, slot = divmod(number, 8)
    if category == 0:
        rates = (0.0, 1e-10, math.nextafter(1e-10, 1.0), 0.1, 0.25, 0.5, 1.0, 1.1)
        return row + [rates[slot]]
    if category == 1:
        row[3:10] = [8, 0, 0, 0, 0, 0, 0]
        row[10], row[11], row[20] = 0.05, 240000, 48
    else:
        row[3:6] = [0, 1280 + 17 * slot, 1710 - 13 * slot]
    return row + [0.0]


def rating(value, fields):
    basis, start, slope, low, high = fields
    return min(high, max(low, start + slope * (value / basis - 1)))


def elemental(row):
    if row[22] == 0:
        return 1
    net = row[18] - row[19]
    if row[22] == 2:
        net = max(net, row[23] - row[24])
    if net < 0:
        return 240 / (240 - net)
    return 1 + net / (240 + 0.45 * net)


def reference(row):
    base = row[3]
    if min(row[4:6]) > 0:
        base = max(row[4:6]) + 0.15 * min(row[4:6])
    power = base * (1 + row[6]) + row[7] * row[8] + row[9]
    half = 450 + 38 * row[1] + 1.45 * row[1] * row[1]
    defense = half / (half + row[11] * (row[25] / (row[25] + row[12])))
    raw = max(0, rating(row[13], row[26:31]) - rating(row[14], row[31:36]) + row[15])
    chance = raw
    if raw > 0.65:
        chance = min(math.nextafter(0.90, 0), 0.65 + 0.25 * math.tanh((raw - 0.65) / 0.30))
    total = max(0, row[16] - 1.5 + row[17] + 1.5 * (raw - chance))
    limit = min(math.nextafter(2.65, 0), 1.50 + 1.15 * (total / (total + 1.40)))
    critical = row[21] < chance
    factor = 1.0
    if critical:
        factor = limit
    tactic = 1.0
    for bit, bonus in enumerate((0.14, 0.18, 0.10, 0.40)):
        if row[20] & (1 << bit):
            tactic += bonus
    factors = [power, row[10], defense, factor, elemental(row), tactic]
    damage = math.prod(factors)
    if len(row) == 37 and row[36] > 1e-10:
        damage *= max(0.0, 1.0 - row[36])
    if row[20] & 32:
        damage *= 0.1
    if row[20] & 16:
        damage *= 0.01
    return factors + [chance, limit], int(critical), max(1, math.floor(damage))


def compare(values, expected, seed, maxima):
    require(len(values) == 11 and int(values[0]) == seed, f"missing or misordered seed {seed}")
    factors, crit, damage = expected
    require((int(values[9]), int(values[10])) == (crit, damage), f"integer or crit mismatch {seed}")
    for index, factor in enumerate(factors):
        error = abs(float(values[index + 1]) - factor)
        require(math.isfinite(error) and error < 1e-9, f"{METRICS[index]} mismatch {seed}: {error}")
        maxima[index] = max(maxima[index], error)


def cross_check(left, right, seed, maxima):
    for index, name in enumerate(METRICS):
        error = abs(float(left[index + 1]) - float(right[index + 1]))
        require(math.isfinite(error) and error < 1e-9, f"{name} Java-Lua mismatch {seed}: {error}")
        maxima[index] = max(maxima[index], error)


def inspect(out, first):
    paths = [out / name for name in ("samples.tsv", "java.tsv", "lua.tsv")]
    maxima = [0.0] * len(METRICS)
    between = [0.0] * len(METRICS)
    comparisons = 0
    projection_only = 0
    flags = set()
    levels = set()
    with paths[0].open("r") as rows, paths[1].open("r") as java, paths[2].open("r") as lua:
        for src, lhs, rhs in zip(rows, java, lua, strict=True):
            row = [float(value) for value in src.split()]
            row[20] = int(row[20])
            expected = reference(row)
            seed = first + comparisons
            require(len(row) == (36 if comparisons < ROWS else 37) and row[0] == seed and 0 <= expected[2] < 2 ** 53, "vector range")
            left, right = lhs.split(), rhs.split()
            if len(row) == 37:
                status = left.pop()
                wanted = "projection_only" if row[3] == 0 else "settled"
                require(status == wanted, f"Java gameplay admission mismatch {seed}: {status}")
                projection_only += status == "projection_only"
            compare(left, expected, seed, maxima)
            compare(right, expected, seed, maxima)
            cross_check(left, right, seed, between)
            flags.add(row[20])
            levels.add(int(row[1]))
            comparisons += 1
    require(comparisons == ROWS + BOUNDARY_ROWS and flags == set(range(64)) and levels == set(range(1, 71)), "missing coverage")
    require(projection_only == 8, "actual settlement vs panel preview coverage")
    return dict(first=first, count=comparisons, actual_settlements=comparisons - projection_only,
                preview_only_actual_rejections=projection_only, historical=ROWS, boundary=BOUNDARY_ROWS, levels=len(levels), flags=len(flags),
                max_abs=dict(zip(METRICS, maxima)), java_lua_max_abs=dict(zip(METRICS, between)),
                sha256={p.name: digest(p) for p in paths})


def execute(command, destination, output_name, label):
    with (destination / output_name).open("xb") as log, (destination / (label + ".err")).open("xb") as errors:
        process = subprocess.Popen(command, cwd=destination, stdout=log, stderr=errors)
        require(process.wait() == 0, f"{label} failed, see {label}.err")
        return process.pid


def cold(args, cp, directory, table, start):
    directory.mkdir()
    source = directory / "samples.tsv"
    with source.open("x", encoding="ascii", newline="\n") as stream:
        for seed in range(start, start + ROWS):
            stream.write("\t".join(map(str, sample(seed, table))) + "\n")
        for index in range(BOUNDARY_ROWS):
            row = boundary_sample(start + ROWS + index, index, table)
            stream.write("\t".join(map(str, row)) + "\n")
    command = ["java", "-Xms64m", "-Xmx384m", "-Djava.io.tmpdir=" + str(directory), "-cp", cp,
               CLASS, str(args.resource_root), str(source), str(directory / "java.tsv")]
    java = execute(command, directory, "probe.log", "java")
    lua = execute([str(args.lua), str(SCRIPT), str(MIRROR), str(source)], directory, "lua.tsv", "lua")
    result = inspect(directory, start)
    result.update(java_pid=java, lua_pid=lua)
    return result


def run(args):
    out = args.output
    require(not out.is_relative_to(args.server_repo), "external server output only")
    require(not out.is_relative_to(HERE.parent), "external client output only")
    out.mkdir(parents=True)
    classes = out / "classes"
    classes.mkdir()
    original = args.resource_root / "Common/Script/Formula/RequiredValueTable.lua"
    probe = args.server_repo / "server-source/src/test/java/org/jfzr/combat/ZenithImpactProbe.java"
    lib = args.server_repo / "app/lib/*"
    cp = os.pathsep.join(map(str, (classes, args.server_jar, lib)))
    inputs = [MIRROR, SCRIPT, Path(__file__), probe, original, args.server_jar, args.lua]
    digests = {path.name: digest(path) for path in inputs}
    require(len(digests) == len(inputs), "ambiguous names")
    table = table_values(original)
    javac = ["javac", "-J-Xmx384m", "-J-Djava.io.tmpdir=" + str(out), "--release", "21",
             "-encoding", "UTF-8", "-cp", cp, "-d", str(classes), str(probe)]
    execute(javac, out, "build.log", "javac")
    runs = [cold(args, cp, out / str(k), table, k) for k in (140001, 160001, 180001)]
    for field in ("java_pid", "lua_pid"):
        require(len({item[field] for item in runs}) == len(runs), "missing independent processes")
    require(all(digest(path) == digests[path.name] for path in inputs), "input drift")
    result = dict(scope="Zenith PvE six factors only; no native client or legacy overlay proof",
                  formal_acceptance=False, inputs=digests, runs=runs)
    with (out / "result.json").open("x", encoding="utf-8") as stream:
        json.dump(result, stream, indent=2, sort_keys=True, allow_nan=False)
    print(json.dumps(result, allow_nan=False))


def command(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("server-repo", "server-jar", "resource-root", "lua", "output"):
        parser.add_argument("--" + option, type=Path, required=True)
    args = parser.parse_args(argv)
    for name, value in vars(args).items():
        setattr(args, name, value.resolve())
    run(args)
