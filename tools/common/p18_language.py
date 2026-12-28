"""【模块职责】核对机主语言包中的原生 FontConfig 与物品名 SQLite，只切换既有语言项。
【上游入口与下游输出】接受独立的语言 ZIP 和游戏根；写原版布局的两份语言数据及 PatchConfig.ini。
【线程模型与不变量】流式校验并暂存单个语言；先备份，最后改语言选择；不改 World、登录或保护设置。
【安全修改指南】只读列明的两个明文 ZIP 成员，保留 BOM 与换行，不在此执行包内脚本。
"""
from contextlib import nullcontext
import hashlib
import json
from pathlib import Path
import re
import stat
import tempfile
import zipfile

from . import p18_files

CATALOG = Path(__file__).resolve().parents[2] / "config" / "p18_language_catalog.json"
FONT_DIR = "kritika_test/resource/Common/Database/"
PATCH = "kritika_test/PatchConfig.ini"
CURRENT = re.compile(r"^([ \t]*Current[ \t]*=[ \t]*)([a-zA-Z0-9_-]+)([ \t]*(?:\r?\n|\r)?$)", re.I)


def manifest():
    return json.loads(CATALOG.read_text(encoding="utf-8"))["locales"]


def split_ini(raw):
    for bom, codec in ((b"\xff\xfe", "utf-16-le"), (b"\xfe\xff", "utf-16-be"), (b"\xef\xbb\xbf", "utf-8")):
        if raw.startswith(bom):
            return bom, codec, raw[len(bom):].decode(codec)
    return b"", "utf-8", raw.decode("utf-8")


def language_row(text):
    lines = text.splitlines(keepends=True)
    in_language = False
    sections, edits = 0, []
    for i, line in enumerate(lines):
        label = line.strip()
        if label.startswith("[") and label.endswith("]"):
            in_language = label.casefold() == "[language]"
            sections += int(in_language)
        elif in_language and CURRENT.fullmatch(line):
            edits.append(i)
    if sections != 1 or len(edits) != 1:
        raise ValueError("expected one [Language] Current entry in PatchConfig.ini")
    return lines, edits[0]


def set_language(raw, locale):
    if len(raw) > 1024 ** 2 or locale not in manifest():
        raise ValueError("unsupported PatchConfig.ini size or locale")
    bom, encoding, text = split_ini(raw)
    lines, index = language_row(text)
    match = CURRENT.fullmatch(lines[index])
    lines[index] = match[1] + locale.lower() + match[3]
    return bom + "".join(lines).encode(encoding)


def pack_entry(archive, expected, target=None):
    files = [info for info in archive.infolist() if info.filename == expected["name"]]
    if len(files) != 1:
        raise ValueError("missing or ambiguous clear language member: " + expected["name"])
    item = files[0]
    if item.flag_bits & 1 or stat.S_ISLNK(item.external_attr >> 16):
        raise ValueError("language member must be an ordinary unencrypted file")
    if item.file_size != expected["bytes"] or item.file_size > 128 * 1024 ** 2:
        raise ValueError("language member length differs from the accepted manifest")
    return read_member(archive, item, expected, target)


def read_member(archive, item, expected, target):
    digest = hashlib.sha256()
    first, length = b"", 0
    sink = target.open("xb") if target is not None else nullcontext()
    with sink as output, archive.open(item) as source:
        while block := source.read(262144):
            if not first:
                first = block[:128]
            digest.update(block)
            length += len(block)
            if output:
                output.write(block)
    if length != expected["bytes"] or digest.hexdigest() != expected["sha256"]:
        raise ValueError("language member checksum mismatch: " + expected["name"])
    if target is not None and p18_files.regular(target) != expected["sha256"]:
        raise ValueError("staged language member checksum mismatch: " + expected["name"])
    return first


def validate(zip_path, locale, folder=None):
    row = manifest()[locale]
    size = row["archive"]["bytes"]
    if not zip_path.is_file() or zip_path.is_symlink() or zip_path.stat().st_size != size:
        raise ValueError("expected the separate, approved ZIP for " + locale)
    if p18_files.digest(zip_path) != row["archive"]["sha256"]:
        raise ValueError("ZIP checksum mismatch: " + locale)
    with zipfile.ZipFile(zip_path) as archive:
        f = row["font"]["name"]
        i = row["items"]["name"]
        font_header = pack_entry(archive, row["font"], folder / f if folder else None)
        item_header = pack_entry(archive, row["items"], folder / i if folder else None)
    marker = ('[FontConfig "' + locale + '"]').encode()
    if font_header.removeprefix(b"\xef\xbb\xbf").splitlines()[0].lower() != marker.lower():
        raise ValueError("font file does not identify its selected locale")
    if not item_header.startswith(b"SQLite format 3\0"):
        raise ValueError("missing native SQLite item dictionary")
    return {"locale": locale, "compressed": size, "font": row["font"]["sha256"], "items": row["items"]["sha256"]}


def switch(game_root, zip_path, locale, backups, apply=False):
    root = p18_files.root_check(game_root)
    patch = p18_files.destination(root, PATCH)
    if not patch.is_file():
        raise ValueError("the original PatchConfig.ini is required")
    row = manifest()[locale]
    with tempfile.TemporaryDirectory(prefix="kritika-p18-lang-") as tmp:
        folder = Path(tmp)
        proof = validate(zip_path, locale, folder)
        current = patch.read_bytes()
        proposed = folder / "PatchConfig.ini"
        selection = set_language(current, locale)
        proposed.write_bytes(selection)
        font = FONT_DIR + row["font"]["name"]
        items = "kritika_test/" + row["items"]["name"]
        sources = {font: folder / row["font"]["name"],
                   items: folder / row["items"]["name"], PATCH: proposed}
        approved = {font: row["font"]["sha256"], items: row["items"]["sha256"],
                    PATCH: hashlib.sha256(selection).hexdigest()}
        result = p18_files.install(root, backups, sources, apply,
                                   expected={PATCH: hashlib.sha256(current).hexdigest()},
                                   expected_sources=approved)
    result.update(proof)
    return result
