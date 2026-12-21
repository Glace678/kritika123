"""【模块职责】把原声指纹绑定到紧凑的时间差分口型文件，可在播放时按音频时钟定位。
【上下游】12 个约定口型、帧标签与置信档；输出不含录音、字幕和私人文件路径的独立二进制。
【不变量】每条第一个时间为零，时间递增，尾部自动回静止，不能拿另一个声音来播同一条曲线。
【修改指南】10ms 格不是 1ms 的面捕；不得把 12 槽称作已经恢复游戏原骨骼/视位。
"""

import re
import struct

HOP = 160
SHAPES = ("REST", "MBP", "FV", "TH", "TDN", "SZ", "SHCH", "A", "E", "I", "O", "U")

MAGIC = b"P18VSYN1"
KEY = re.compile(r"^[A-Za-z0-9_.-]{1,80}$")
PHONES = {
    "REST": ("sil", "pau", "_"),
    "MBP": ("m", "b", "p", "pʰ", "m̩"),
    "FV": ("f", "v", "ɸ", "β"),
    "TH": ("θ", "ð"),
    "TDN": ("t", "d", "n", "l", "ɾ", "tʰ", "k", "g", "ŋ"),
    "SZ": ("s", "z", "ts", "dz", "tsʰ"),
    "SHCH": ("ʃ", "ʒ", "tʃ", "dʒ", "ɕ", "tɕ", "tɕʰ", "ʂ", "tʂ"),
    "A": ("a", "ɑ", "æ", "ɐ", "ʌ"),
    "E": ("e", "ɛ", "ə", "ɜ", "ɤ"),
    "I": ("i", "ɪ", "j", "ɨ"),
    "O": ("o", "ɔ", "ɒ"),
    "U": ("u", "ʊ", "w", "y", "ɯ"),
}
LOOKUP = {phone: SHAPES.index(key) for key, phones in PHONES.items() for phone in phones}


def align(labels, confidence, times, samples):
    previous = 0
    covered = 0
    for row in times:
        begin, end, phone = row["start_ms"], row["end_ms"], row["ipa"]
        if (
            type(begin) is not int
            or type(end) is not int
            or not previous <= begin < end
            or end * 16 > samples
        ):
            raise ValueError("invalid/overlapping supplied phoneme timing")
        if phone not in LOOKUP:
            raise ValueError("unmapped supplied IPA phone: " + str(phone))
        low = (begin + 5) // 10
        high = (end + 5) // 10
        labels[low:high] = LOOKUP[phone]
        confidence[low:high] = 15
        covered += max(0, high - low)
        previous = end
    return covered


def varint(n):
    out = bytearray()
    while n >= 128:
        out.append((n & 127) | 128)
        n >>= 7
    out.append(n)
    return out


def take_var(buf, pos):
    n = 0
    for shift in (0, 7, 14):
        if pos >= len(buf):
            raise ValueError("short time delta")
        b = buf[pos]
        pos += 1
        n |= (b & 127) << shift
        if not b & 128:
            return n, pos
    raise ValueError("time delta out of range")


def event_runs(labels, conf):
    runs = []
    start = 0
    for i in range(1, len(labels) + 1):
        if i < len(labels) and labels[i] == labels[start]:
            continue
        score = int(conf[start:i].sum()) // (i - start)
        runs.append((start, int(labels[start]), score))
        start = i
    return runs


def header(count, source):
    if not 1 <= count <= 24000:
        raise ValueError("one to 24,000 selected clips required")
    return MAGIC + struct.pack("<IB", count, len(SHAPES)) + bytes.fromhex(source)


def encode(key, sha, samples, runs):
    if not KEY.fullmatch(key):
        raise ValueError("invalid public clip key")
    identity = key.encode("ascii")
    out = bytearray([len(identity)])
    out.extend(identity)
    out.extend(bytes.fromhex(sha))
    out.extend(struct.pack("<IH", samples, len(runs)))
    last = 0
    for tick, which, confidence in runs:
        out.extend(varint(tick - last))
        out.append((confidence << 4) | which)
        last = tick
    return out


def prefix(stream):
    fixed = stream.read(45)
    if len(fixed) != 45 or fixed[:8] != MAGIC or fixed[12] != len(SHAPES):
        raise ValueError("unexpected viseme header")
    count = struct.unpack_from("<I", fixed, 8)[0]
    if not 1 <= count <= 24000:
        raise ValueError("unexpected number of selected voices")
    return count, fixed[13:].hex()


def clip(buf, at):
    if at >= len(buf):
        raise ValueError("short clip record")
    size = buf[at]
    at += 1
    key = buf[at : at + size].decode("ascii")
    at += size
    if not KEY.fullmatch(key) or at + 38 > len(buf):
        raise ValueError("unexpected record name/header")
    sha = buf[at : at + 32].hex()
    samples, count = struct.unpack_from("<IH", buf, at + 32)
    at += 38
    if not 400 <= samples <= 120 * 16000 or not 1 <= count <= 12001:
        raise ValueError("invalid sample or cue count")
    rows = []
    tick = 0
    for i in range(count):
        delta, at = take_var(buf, at)
        tick += delta
        if (
            at >= len(buf)
            or (i == 0 and tick != 0)
            or (i and not delta)
            or tick >= (samples + HOP - 1) // HOP
        ):
            raise ValueError("invalid cue time sequence")
        packed = buf[at]
        at += 1
        which = packed & 15
        if which >= len(SHAPES):
            raise ValueError("unknown mouth slot")
        rows.append([tick, which, packed >> 4])
    return {"key": key, "audio_sha256": sha, "samples_16k": samples, "cues": rows}, at


def lookup(path, key):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 32 * 1024**2:
        raise ValueError("unexpected cue pack")
    with path.open("rb") as stream:
        count, source = prefix(stream)
        buf = stream.read()
    seen = set()
    result = None
    offset = 0
    for _ in range(count):
        data, offset = clip(buf, offset)
        if data["key"] in seen:
            raise ValueError("repeated clip key")
        seen.add(data["key"])
        if data["key"] == key:
            result = data
    if offset != len(buf) or result is None:
        raise ValueError("trailing data or missing chosen clip")
    return dict(result, shape_names=list(SHAPES), hop_ms=10, native_expression_sha256=source)
