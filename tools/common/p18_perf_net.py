"""【职责】对两个本进程创建、只互连回环的 UDP 套接字进行真正的四时间戳和有序号测量。
【上下游】固定样本数→本机 RTT、RFC3550 抖动、最近最多 60 个序号的未回数。不接受外部地址。
【不变量】受控忽略应答只用于测试，不叫公网丢包；没有独立时钟基线就不冒报设备漂移。
【修改指南】始终限制端点、样本、时长；不能推断其他玩家、提供商或游戏服务器的网络。
"""

import argparse
import ctypes as C
import json
import math
import select
import socket
import statistics
import struct
import threading
import time

ASK = struct.Struct("!4sIQ")
REPLY = struct.Struct("!4sIQQQ")


def serve(sock, count, omit):
    for _ in range(count):
        raw = sock.recv(ASK.size)
        s1 = time.monotonic_ns()
        tag, i, t0 = ASK.unpack(raw)
        if tag != b"P26Q" or i in omit:
            continue
        sock.send(REPLY.pack(b"P26A", i, t0, s1, time.monotonic_ns()))


def record(sock, send, heard, until):
    while time.monotonic() < until:
        wait = max(0.0, until - time.monotonic())
        if not select.select([sock], [], [], wait)[0]:
            return
        raw = sock.recv(REPLY.size)
        t3 = time.monotonic_ns()
        if len(raw) != REPLY.size:
            continue
        tag, i, t0, s1, s2 = REPLY.unpack(raw)
        if tag == b"P26A" and send.get(i) == t0 and i not in heard:
            heard[i] = (t0, s1, s2, t3)


def aggregate(count, heard):
    lo = max(0, count - 60)
    window = [i for i in range(lo, count) if i in heard]
    rtts = []
    offsets = []
    oneway = None
    j = 0.0
    deltas = []
    for t0, s1, s2, t3 in heard.values():
        rtts.append(((t3 - t0) - (s2 - s1)) / 1e6)
        offsets.append(((s1 - t0) + (s2 - t3)) / 2e6)
        leg = (t3 - s2) / 1e6
        if oneway is not None:
            delta = leg - oneway
            j += (abs(delta) - j) / 16
            deltas.append(delta)
        oneway = leg
    rows = count - lo
    miss = rows - len(window)
    return dict(
        probes=count,
        replies=len(heard),
        last_window=rows,
        missing_in_window=miss,
        unanswered_fraction=miss / rows,
        rtt_p50_ms=statistics.median(rtts) if rtts else None,
        rtt_max_ms=max(rtts, default=None),
        interarrival_jitter_ms=j if deltas else None,
        four_timestamp_offset_p50_ms=statistics.median(offsets) if offsets else None,
        sequence_delta_ms=deltas,
        same_machine_clock=True,
        physical_network=False,
    )


def exchange(count=64, omit=()):
    if not 8 <= count <= 64:
        raise ValueError("8..64 local samples required")
    with (
        socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as client,
        socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as server,
    ):
        for s in (client, server):
            s.bind(("127.0.0.1", 0))
            s.settimeout(1)
        client.connect(server.getsockname())
        server.connect(client.getsockname())
        runner = threading.Thread(
            target=serve, args=(server, count, set(omit)), daemon=True
        )
        runner.start()
        send = {}
        heard = {}
        try:
            for i in range(count):
                t = time.monotonic_ns()
                send[i] = t
                client.send(ASK.pack(b"P26Q", i, t))
                record(client, send, heard, time.monotonic() + 0.002)
            record(client, send, heard, time.monotonic() + 0.016)
        finally:
            runner.join(timeout=1.2)
        if runner.is_alive():
            raise RuntimeError("controlled receiver did not finish")
    return aggregate(count, heard)


def register(cmds):
    p = cmds.add_parser(
        "perf", help="实测自己的回环 UDP，不接受外部主机，不请求权限或账户"
    )
    p.add_argument(
        "--samples", type=int, choices=range(8, 65), metavar="8..64", default=60
    )
    p.set_defaults(run=as_command)


def as_command(a):
    v = exchange(a.samples)
    v.pop("sequence_delta_ms")
    v["scope"] = "real UDP: two local endpoints; not the game WAN"
    return v
