# 【模块职责】核对界面静态词条、翻译覆盖表与字体字形代码表，不播放影片，不改游戏目录。
# 【上游入口与下游输出】localization-flash 显式接收资源路径，向标准输出给出统计与摘要，不写出原始资产。
# 【线程模型与不变量】单线程串行读取；可见文本、常量引用、直接字形、回落字体分别核算。
# 【安全修改指南（供人类与轻量 AI 阅读）】字形记录不等于正确显示。未确定的前缀、直接标签及命令不得硬翻。

from collections import Counter
from hashlib import sha256
import json
from pathlib import Path

from . import labels
from .movie import Inventory, LIMIT
from .polish import HANGUL, HEADER, entry


INLINE = "8d86bd8b5f1bdddaa3c9668c8674b6673e33a9278dc9a6e0c97679f9eb3dc011"
INTERFACE = "de4ec54d82d8e7f7781227961e6082fdd322d45692d76bc0cf36548de79bfe9f"
EXPECTED_MAP = b'map "$NormalFont" = "FZZhunYuan-M02" Normal 0.9\r\n'
FACE = "FZZhunYuan-M02"


def register(commands):
    parser = commands.add_parser("localization-flash", help="Read-only UI and glyph audit; not a rendering test")
    parser.add_argument("--ui-swf", required=True, type=Path)
    parser.add_argument("--dictionary", required=True, type=Path)
    parser.add_argument("--font-library", action="append", type=Path, default=[])
    parser.set_defaults(handler=command)


def fingerprint(items):
    value = sha256()
    for item in sorted(items):
        raw = str(item).encode("utf-8")
        value.update(len(raw).to_bytes(4, "little"))
        value.update(raw)
    return value.hexdigest()


def mark(material):
    return {"count": len(material), "sha256": fingerprint(material)}


def literals(uses, terms):
    names = {k for k in uses if k.startswith("UiAs.")}
    controls = {k for k in uses if HANGUL.search(k)}
    known = terms & names
    stems = sorted((x for x in names - known if x.endswith(".")))
    dynamic = {p for p in stems if any(key.startswith(p) for key in terms)}
    missing = names - known
    return {
        "keyPushSites": sum(uses[key] for key in names), "distinctKeys": len(names),
        "exactKeys": len(known), "missingExact": mark(missing),
        "prefixWithChildren": mark(dynamic), "otherMissing": mark(missing - dynamic),
        "hangulLiteralCandidates": len(controls), "hangulInDictionary": len(terms & controls),
        "slashControlCandidates": mark({k for k in controls if k.startswith("/")}),
        "hangulOutsideDictionary": mark(controls - terms),
    }


class Dictionary:
    def __init__(self):
        self.keys = set()
        self.points = Counter()
        self.explicit_boxes = 0
        self.hash = sha256()

    def row(self, raw):
        key, value = entry(raw)
        if key in self.keys:
            raise ValueError("Duplicate key")
        self.keys.add(key)
        self.explicit_boxes += int("\u25a1" in value)
        self.points.update(map(ord, value))

    def header(self, source):
        for expected in (HEADER[0], HEADER[1], EXPECTED_MAP):
            raw = source.readline()
            self.hash.update(raw)
            if raw != expected:
                raise ValueError("Unexpected font map")

    def read(self, path):
        if not path.is_file() or path.is_symlink() or path.stat().st_size > 40 * 1024 * 1024:
            raise ValueError("Expected a reviewed local overlay")
        trailer = False
        with path.open("rb") as source:
            self.header(source)
            for raw in source:
                self.hash.update(raw)
                if trailer:
                    raise ValueError("Content after closing line")
                trailer = raw == b"\r\n"
                if not trailer:
                    self.row(raw)
        if not trailer or self.hash.hexdigest() not in (INLINE, INTERFACE):
            raise ValueError("Expected an audited overlay")
        return self

    def summary(self):
        return {
            "keys": len(self.keys), "valueCodepoints": len(self.points),
            "valueUnits": self.points.total(), "explicitBoxRows": self.explicit_boxes,
            "sha256": self.hash.hexdigest(),
        }


def coverage(points, present):
    missing = set(points) - set(present)
    ideograms = {x for x in missing if 0x3400 <= x < 0xa000 or 0x20000 <= x < 0x32400}
    return {
        "missing": mark(missing), "missingOccurrences": sum(points[k] for k in missing),
        "missingCjkRanges": mark(ideograms), "literalBoxAvailable": 0x25a1 in present,
        "outsideBmp": len([k for k in points if k > 0xffff]),
    }


def fonts(inputs, points):
    if len(inputs) > 4:
        raise ValueError("Choose at most four local font libraries")
    hashes = set()
    bindings = []
    results = []
    for path in inputs:
        if not path.is_file() or path.is_symlink() or path.stat().st_size > LIMIT:
            raise ValueError("Unexpected font library")
        inventory = Inventory(path.read_bytes())
        if inventory.digest in hashes:
            raise ValueError("Duplicate font library")
        hashes.add(inventory.digest)
        details = {"movie": inventory.receipt(), "perFace": []}
        for identity, face in inventory.fonts.items():
            if face.name == FACE:
                bindings.append({"source": inventory.digest, "id": identity})
            details["perFace"].append({
                "id": identity, "codes": coverage(points, set(face.codes)),
                "shapeCandidates": coverage(points, face.recorded),
            })
        results.append(details)
    return {"normalName": FACE, "staticNameMatches": bindings, "files": results}


def report(movie_path, table_path, libraries):
    movie = labels.original(movie_path)
    terms = Dictionary().read(table_path)
    usage = literals(movie.actions.uses, terms.keys)
    expected = labels.checked_names(movie.actions.uses)
    if terms.hash.hexdigest() == INTERFACE and not expected.keys() <= terms.keys:
        raise ValueError("Reviewed names missing")
    return {
        "file": movie.receipt(), "lookup": usage, "dictionary": terms.summary(),
        "fonts": fonts(libraries, terms.points), "verifiedVisibleLabels": None,
        "formalAcceptance": False,
        "limits": [
            "Static push sites are not a count of executed lookups. Some constants are commands or diagnostics.",
            "Counts include raw tags, whitespace and parameters. A nonempty font record does not prove a glyph.",
            "Host font resolution, fallback, composition and native on-screen rendering are not replayed.",
        ],
    }


def command(args):
    result = report(args.ui_swf, args.dictionary, args.font_library)
    print(json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2))
    if result["lookup"]["missingExact"]["count"] or result["dictionary"]["explicitBoxRows"]:
        return 1
    return 0
