# 【模块职责】逐张校验独立压缩的地图片段，交回原始字节；不依赖工作机目录或游戏安装。
# 【上游入口与下游输出】离线预载器从同版清单创建 MapSource，打包与回放读同一份源数据。
# 【线程模型与不变量】不可变摘要；每个读者独立打开、验证、解码一帧。杜绝共享游标、跨帧尾巴和未声明长度。
# 【安全修改指南（供人类与轻量 AI 阅读）】重跑 test_zenith_map_depot.py；不能把压缩帧的哈希当作原图哈希。

from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
import stat


MAX_RAW = 64 << 20
MAX_STORED = 68 << 20


def require(condition, cause):
    if not condition:
        raise ValueError(cause)


def checked_frame(data, expected):
    try:
        import zstandard
    except ImportError as exc:
        raise ValueError("compressed map sources require python-zstandard") from exc
    try:
        header = zstandard.get_frame_parameters(data)
        require(header.content_size == expected, "wrong map source length")
        require(header.window_size <= MAX_RAW, "unsupported map window size")
        require(header.has_checksum and not header.dict_id, "map requires an independent checksum frame")
        decoder = zstandard.ZstdDecompressor()
        return decoder.decompress(data, max_output_size=expected, allow_extra_data=False)
    except zstandard.ZstdError as exc:
        raise ValueError("invalid map source frame") from exc


def identity(path):
    info = path.stat(follow_symlinks=False)
    require(stat.S_ISREG(info.st_mode), "expected a plain map source")
    return info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_ino, info.st_dev


@dataclass(frozen=True)
class MapSource:
    path: Path
    stored: int
    decoded: int
    stored_hash: str
    source_hash: str

    def read(self):
        require(type(self.decoded) is int and 1 <= self.decoded <= MAX_RAW, "unsupported map length")
        require(type(self.stored) is int and 1 <= self.stored <= MAX_STORED, "unsupported packed length")
        require(self.path.resolve(strict=True) == self.path.absolute(), "map source alias")
        before = identity(self.path)
        require(before[0] == self.stored, "packed length changed")
        with self.path.open("rb") as stream:
            data = stream.read(self.stored + 1)
        require(before == identity(self.path) and len(data) == self.stored, "map source changed")
        require(sha256(data).hexdigest() == self.stored_hash, "packed map digest mismatch")
        raw = checked_frame(data, self.decoded)
        require(len(raw) == self.decoded, "map decode length mismatch")
        require(sha256(raw).hexdigest() == self.source_hash, "original map digest mismatch")
        return raw
