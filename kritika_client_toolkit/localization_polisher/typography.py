"""【模块职责】用真实字形与字宽对照两套本地字库，可选在独立目录生成纯映射候选。
【上游入口与下游输出】客户端 localization-typography 命令接收固定语言覆盖和两份字体，输出离线统计。
【线程模型与不变量】只改候选的字体库名和面名字节，不覆写输入或任何键值；按整数原始字宽比较。
【安全修改指南（供人类与轻量 AI 阅读）】必须保留静态与显示的证据界线。字距、重排和屏幕验收仍看本机。
"""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import tempfile

from .flash import Dictionary, EXPECTED_MAP, FACE, INTERFACE, visible_coverage
from .movie import Inventory, LIMIT
from .outlines import spacing
from .polish import HEADER, PROTECTED, entry

PRIMARY = "c453db987823f4e6730a4f7131a4fb770922d3637bc60885768d8359d6f58d02"
ALTERNATE = "dc6e3996d195ddf94a81c1caeb59b10c3c7bf44832af5c5d3000a1ef64db3daf"
FAMILY = "Noto Sans CJKT Medium"
BINDING = b'fontlib "fonts_global.swf"\r\nmap "$NormalFont" = "Noto Sans CJKT Medium" Normal 0.9\r\n'


def register(commands):
    parser = commands.add_parser("localization-typography", help="Private comparison; never installs a font")
    parser.add_argument("--dictionary", required=True, type=Path)
    parser.add_argument("--primary-font", required=True, type=Path)
    parser.add_argument("--global-font", required=True, type=Path)
    parser.add_argument("--new-root", type=Path, help="Optional empty preview root outside the input trees")
    parser.set_defaults(handler=command)


def read_face(path, expected, name, terms):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > LIMIT:
        raise ValueError("Use the owner-supplied font library")
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != expected:
        raise ValueError("Font library identity mismatch")
    faces = [f for f in Inventory(raw, terms.points).fonts.values() if f.name == name]
    if len(faces) != 1 or faces[0].tag != 75 or not faces[0].advances:
        raise ValueError("Expected a unique DefineFont3 face with advances")
    face = faces[0]
    covered, _ = face.inspected
    widths = {}
    for code, width in zip(face.codes, face.advances, strict=True):
        if code in terms.points and width > 0 and (code in covered or spacing(code)):
            widths[code] = width
    return visible_coverage(terms.points, face.inspected), widths


def classify(labels, default, alternative):
    """Compare plain values only; substitutions, markup and line breaks have no known rendered width."""
    counts = Counter()
    delta = []
    for text in labels:
        if not text or PROTECTED.search(text) or not text.strip():
            counts["formattedOrBlank"] += 1
            continue
        codes = list(map(ord, text))
        if any(key not in default or key not in alternative for key in codes):
            counts["incompleteMetrics"] += 1
            continue
        before = sum(default[c] for c in codes)
        after = sum(alternative[c] for c in codes)
        counts["plainMeasured"] += 1
        counts["wider"] += int(after > before)
        counts["over10percent"] += int(after * 10 > before * 11)
        counts["over25percent"] += int(after * 4 > before * 5)
        delta.append((after - before) * 10000 // before)
    delta.sort()
    bands = {}
    if delta:
        for p in (5, 50, 95, 99, 100):
            bands[str(p)] = delta[(p * len(delta) - 1) // 100]
    return {"counts": dict(counts), "deltaBasisPointsFloor": bands}


def payload(raw):
    original = HEADER[0] + HEADER[1] + EXPECTED_MAP
    if not raw.startswith(original):
        raise ValueError("Unrecognized base header")
    return raw[len(original):]


def labels(body):
    for line in body.splitlines(keepends=True):
        if line != b"\r\n":
            _, text = entry(line)
            yield text


def publish(root, inputs, expected, body):
    if any(root.resolve().is_relative_to(path.resolve().parent) for path in inputs):
        raise ValueError("Use a fresh directory away from the originals")
    root.mkdir(mode=0o700)
    target = root / "Resource/Common/Database"
    target.mkdir(parents=True)
    path = target / "FontConfig_zh-Hans.txt"
    header = HEADER[0] + BINDING
    with tempfile.TemporaryDirectory(dir=root) as private:
        pending = Path(private) / "mapping"
        with pending.open("xb") as stream:
            stream.write(header)
            stream.write(body)
        with pending.open("rb") as stream:
            if stream.read(len(header)) != header or stream.read() != body:
                raise ValueError("Candidate bytes changed")
        if path.exists() or path.is_symlink():
            raise ValueError("Unexpected destination")
        pending.rename(path)
    with path.open("rb") as stream:
        if sha256(stream.read()).hexdigest() != expected:
            raise ValueError("Candidate identity mismatch")


def compare(dictionary, primary, alternate, destination=None):
    terms = Dictionary().read(dictionary)
    if terms.hash.hexdigest() != INTERFACE:
        raise ValueError("Use the audited interface overlay")
    current, widths = read_face(primary, PRIMARY, FACE, terms)
    proposal, metrics = read_face(alternate, ALTERNATE, FAMILY, terms)
    raw = dictionary.read_bytes()
    if sha256(raw).hexdigest() != INTERFACE:
        raise ValueError("Dictionary changed")
    body = payload(raw)
    layout = classify(labels(body), widths, metrics)
    candidate = sha256(HEADER[0] + BINDING + body).hexdigest()
    if destination:
        if proposal["missing"]["count"] or not proposal["nonempty"]:
            raise ValueError("Alternative outline coverage incomplete")
        publish(destination, [dictionary, primary, alternate], candidate, body)
    return {
        "primary": current, "alternative": proposal, "plainAdvances": layout,
        "dictionary": terms.summary(), "candidate": candidate, "sameBody": sha256(body).hexdigest(),
        "profiles": {FACE: PRIMARY, FAMILY: ALTERNATE}, "formalAcceptance": False,
        "limitations": [
            "No native load, fallback, substitution, line wrapping, shaping or pixel proof.",
            "A changed glyph advance is a screening signal, not an assertion of visible clipping.",
            "Literal box symbols and spelling are unchanged. No font data is copied.",
        ],
    }


def command(args):
    result = compare(args.dictionary, args.primary_font, args.global_font, args.new_root)
    print(json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2))
    if result["alternative"]["missing"]["count"] or result["dictionary"]["explicitBoxRows"]:
        return 1
    return 0
