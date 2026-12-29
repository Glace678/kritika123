"""【模块职责】读取自建普通关卡缓存；CHD 记录指向带校验信息的 Zstd 信封。
【上游入口与下游输出】关卡读取和增量编译共用按原始 XML 字节验证的缓存接口。
【线程模型与不变量】单个读取者持有页文件和映射，打开失败也应立即释放两者。
【安全修改指南】保留旧代次逐个信封的校验，不能把同路径或修改时间当作相同数据。"""

from contextlib import ExitStack
import hashlib
import json
from pathlib import Path
import re
import struct
import sys
import zstandard as zs

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.append(str(ROOT))
from kritika_client_toolkit.fast_streaming import chd_perfect_hash as chd
from kritika_client_toolkit.fast_streaming.chd_hash import canonical, crc32c

FMT = "P18-PLAIN-STAGE-1"
ENVELOPE = struct.Struct("<4sII32s")
MAX = 8_000_000
ALIGN = 65536


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


ARTIFACTS = ("xml.zdict", "keys.chd", "pages.bin", "doors.tsv")


def artifact_digests(folder):
    result = {}
    for name in ARTIFACTS:
        with (folder / name).open("rb") as source:
            result[name] = hashlib.file_digest(source, "sha256").hexdigest()
    return result


def verify_artifacts(folder, expected):
    if artifact_digests(folder) != expected:
        raise ValueError("Stage 缓存的已落盘文件与代次清单不符")


def key_for(name):
    name = canonical(name)
    if not (
        name in ("database/dblist.xml", "database/stagelist.xml")
        or (name.startswith("database/stage/") and name.endswith(".xml"))
    ):
        raise ValueError("仅处理本机普通数据库 Stage XML")
    return name


def generation(root):
    head = json.loads((root / "current.json").read_text())
    if head["format"] != FMT or not re.fullmatch("[a-f0-9]{64}", head["id"]):
        raise ValueError("不是 P18 普通数值缓存")
    return root / head["id"]


class Store:
    def __init__(self, path):
        self.folder = generation(Path(path))
        raw = (self.folder / "manifest.json").read_bytes()
        if sha(raw) != self.folder.name:
            raise ValueError("缓存代次清单摘要不一致")
        self.meta = json.loads(raw)
        with ExitStack() as opened:
            self.index = opened.enter_context(chd.Index(self.folder / "keys.chd"))
            self.file = opened.enter_context((self.folder / "pages.bin").open("rb"))
            self.dictionary = (self.folder / "xml.zdict").read_bytes()
            if sha(self.dictionary) != self.meta["dictionary_sha256"]:
                raise ValueError("Stage 字典摘要不一致")
            self.decoder = zs.ZstdDecompressor(dict_data=zs.ZstdCompressionDict(self.dictionary))
            self._opened = opened.pop_all()

    def close(self):
        self._opened.close()

    def verify_for_reuse(self):
        expected = self.meta.get("artifact_sha256")
        if expected is not None:
            verify_artifacts(self.folder, expected)
            return
        # Older manifests signed each original envelope, the index and the door table separately.
        if (self.folder / "pages.bin").stat().st_size != self.meta["page_bytes"]:
            raise ValueError("旧 Stage 缓存页文件长度不符")
        if sha((self.folder / "doors.tsv").read_bytes()) != self.meta["gate_table_sha256"]:
            raise ValueError("旧 Stage 门表摘要不一致")
        for key in self.meta["files"]:
            self.read(key)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def blob(self, name):
        name = key_for(name)
        if name not in self.meta["files"]:
            raise KeyError(name)
        _, row = self.index.locate(name)
        if row is None or row.codec != chd.STORED or row.stored > MAX + 4096:
            raise ValueError("不存在可读的已登记信封")
        self.file.seek(row.offset)
        data = self.file.read(row.stored)
        if len(data) != row.stored or crc32c(data) != row.checksum:
            raise ValueError("Stage 信封 CRC32C 不匹配")
        return data

    def read(self, name):
        name = key_for(name)
        data = self.blob(name)
        magic, n, crc, pin = ENVELOPE.unpack_from(data)
        source = self.meta["files"][name]
        source_sha = source["sha256"]
        if (
            magic != b"P18Z"
            or not 0 < n <= MAX
            or n != source["bytes"]
            or pin.hex() != source_sha
        ):
            raise ValueError("Stage 信封头部与清单不匹配")
        wrapped = memoryview(data)[ENVELOPE.size :]
        if zs.frame_content_size(wrapped) != n:
            raise ValueError("压缩帧原长与已登记 XML 不一致")
        out = self.decoder.decompress(wrapped, max_output_size=n)
        if len(out) != n or sha(out) != source_sha or crc32c(out) != crc:
            raise ValueError("Stage 原始 XML 字节校验不一致")
        return out
