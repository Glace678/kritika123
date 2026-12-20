# 【模块职责】把 duel 的同一套输入和已核验的历史录像交给 Java 21 练习裁判，双方逐帧一致才记分。
# 【上游入口与下游输出】命令行明确选择自建 JAR 及只读旧录像，新录像需独占路径；输入数据不能选择程序。
# 【线程模型与不变量】给定顺序一场一期，复演不覆盖磁盘状态，只有胜负判定与快照都一致才输出新录像。
# 【安全修改指南（供人类与轻量 AI 阅读）】只用于本地训练。不是联网对局或身份鉴别，不向正式账号写回。
import hashlib
import math
import os
import struct
import sys
import subprocess
import zlib

from zenith_physics_duel import duel
from zenith_practice_tape import LIMIT, MAX_BYTES, canonical, judge_input, pack, require, stream_hash, unpack


def read_tape(path):
    require(path.is_file(), "a practice tape must be a local file")
    with path.open("rb") as source:
        raw = source.read(MAX_BYTES + 1)
    try:
        data, digest = unpack(raw)
    except zlib.error as error:
        raise ValueError("damaged practice tape") from error
    return raw, data, digest


def invoke(file, stream, style=False):
    path = file.resolve(strict=True)
    require(path.is_file() and path.suffix.lower() == ".jar", "supply one trusted local JAR")
    require(os.pathsep not in str(path), "only one class path is permitted")
    cmd = ["java", "-Xms32m", "-Xmx256m", "-cp", str(path), "org.jfzr.pvp.arena.PracticeSeason"]
    if style:
        cmd.append("--style-director")
    try:
        result = subprocess.run(cmd, input=stream, stdout=subprocess.PIPE, timeout=180)
    except subprocess.TimeoutExpired as error:
        raise ValueError("practice replay timed out") from error
    require(result.returncode == 0, "Java rejected the practice season")
    return result.stdout.decode("ascii").splitlines()


def standing(fields, owner):
    uid, hp, score, spread, volatility = fields
    require(int(uid) == owner and 0 <= int(hp) <= 10000, "invalid owner or health")
    values = [float(score), float(spread), float(volatility)]
    require(all(map(math.isfinite, values)) and min(values[1:]) > 0, "invalid rating")
    return dict(uid=owner, hp=int(hp), points=values[0], deviation=values[1], volatility=values[2])


GRADES = ("D", "C", "B", "A")
STYLE_CUES = {
    "NONE": "No style cue",
    "CLEAN_HIT": "Clean hit",
    "CLEAN_EVADE": "Clean evade",
    "BURST_ESCAPE": "Burst escape",
    "MIX_IT_UP": "Mix it up",
}


def style_row(text):
    peak, current, key, count = text.split(",")
    require(peak in GRADES and current in GRADES and GRADES.index(current) <= GRADES.index(peak),
            "invalid practice grade")
    require(key in STYLE_CUES and count.isascii() and count.isdecimal() and 0 <= int(count) <= 45,
            "invalid practice cue")
    require((key == "NONE") == (count == "0"), "inconsistent practice cue")
    return dict(peak=peak, current=current, cue=STYLE_CUES[key], announcements=int(count))


def judge(args, data, digest):
    history = args.prior_tape
    require(len(history) < 256, "a local season has at most 256 games")
    stream = bytearray(struct.pack(">4sI", b"PSL1", len(history) + 1))
    schedule = []
    for path in history:
        _, previous, stamp = read_tape(path)
        stream.extend(judge_input(previous, stamp))
        schedule.append((previous["uids"], stamp))
    stream.extend(judge_input(data, digest))
    schedule.append((data["uids"], digest))
    style = args.style_director
    result = invoke(args.judge_jar, stream, style)
    require(len(result) == len(schedule), "incomplete season")
    table = {}
    games = []
    for line, (seats, expected) in zip(result, schedule, strict=True):
        row = line.split("\t")
        columns = 11
        if style:
            columns = 13
        require(len(row) == columns and row[0] == expected.hex(), "wrong match digest")
        first = standing(row[1:6], seats[0])
        second = standing(row[6:11], seats[1])
        if style:
            first["style"] = style_row(row[11])
            second["style"] = style_row(row[12])
        table[seats[0]] = first
        table[seats[1]] = second
        games.append(dict(states_sha256=row[0], players=[first, second]))
    standings = sorted(table.values(), key=lambda item: (-item["points"], item["uid"]))
    return dict(scope="local practice only", games=games, standings=standings)


def validate(args):
    require(args.judge_jar is not None, "missing --judge-jar")
    require(bool(args.watch_tape) != bool(args.save_tape), "choose one of --save-tape and --watch-tape")
    if args.save_tape:
        require(args.save_tape.suffix == ".zdl", "a new practice tape must end in .zdl")
        require(not args.save_tape.exists(), "practice tape already exists")
        if args.output:
            require(not args.output.exists(), "result file already exists")
            require(args.output.resolve() != args.save_tape.resolve(), "separate result and tape required")


def ranked(api, request, source, args):
    validate(args)
    if args.watch_tape:
        require(set(request) <= {"camera", "backend"}, "watch uses only tape inputs")
        raw, data, digest = read_tape(args.watch_tape)
        result = duel(api, dict(data, **request), source)
        require(stream_hash(result) == digest, "tape differs from current native build")
    else:
        data = canonical(request)
        result = duel(api, request, source)
        digest = stream_hash(result)
        raw = pack(data, digest)
        require(unpack(raw) == (data, digest), "input archive roundtrip drift")
    return finish(args, data, digest, raw, result)


def accepted_match(args, result):
    validate(args)
    data = canonical(result)
    digest = stream_hash(result)
    raw = pack(data, digest)
    require(unpack(raw) == (data, digest), "input archive roundtrip drift")
    return finish(args, data, digest, raw, result)


def finish(args, data, digest, raw, result):
    season = judge(args, data, digest)
    final = season["games"][-1]["players"]
    for actor, player in zip(result["last"]["actors"], final, strict=True):
        require(actor["uid"] == player["uid"] and actor["fields"]["hp"] == player["hp"], "score drift")
    season["tape"] = dict(bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest(), under_18_kib=len(raw) < LIMIT)
    result["practice"] = season
    if args.style_director:
        for seat, player in enumerate(final, 1):
            style = player["style"]
            print("Seat {} style {} (peak {}): {}".format(
                seat, style["current"], style["peak"], style["cue"]), file=sys.stderr)
    if args.save_tape:
        with args.save_tape.open("xb") as output:
            output.write(raw)
            output.flush()
            os.fsync(output.fileno())
    return result
