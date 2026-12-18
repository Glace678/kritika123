# 【模块职责】只读核对七份国服副本结算 XML 的标准位置，报告大小与 SHA-256。
# 【上游入口与下游输出】输入已导出 Resource/Common/Database 目录，输出 JSON，不修改或上传文件。
# 【线程模型与不变量】只沿国服固定哈希清单中的已核准相对路径访问，不跟随链接或扫描存档。
# 【安全修改指南（供人类与轻量 AI 阅读）】未知版本不回退；路径与摘要不是业务语义或实际开服验证。
import argparse
import hashlib
import json
from pathlib import Path
import re
import stat
from xml.etree import ElementTree

INDEX_SHA256 = "697afc0b4f0cb6142894e7f3adeb3973f5211371eb391d3d344f1ef5bb8ffbdd"
MAX_BYTES = 24 << 20


def regular(root, relative):
    current = root
    parts = relative.split("/")
    for depth, part in enumerate(parts):
        current /= part
        meta = current.lstat()
        windows_attributes = getattr(meta, "st_file_attributes", 0)
        if stat.S_ISLNK(meta.st_mode) or windows_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError("link_or_reparse_point")
        expected = stat.S_ISREG if depth == len(parts) - 1 else stat.S_ISDIR
        if not expected(meta.st_mode):
            raise ValueError("not_expected_file_type")
    if not 0 < meta.st_size <= MAX_BYTES:
        raise ValueError("file_size_outside_limit")
    return current, meta.st_size


def required(raw):
    if b"<!DOCTYPE" in raw.replace(b"\0", b""):
        raise ValueError("dtd_not_supported")
    document = ElementTree.fromstring(raw)
    listing = document.find("./ItemDropRuleInfos")
    if listing is None:
        raise ValueError("missing_include_list")
    paths = []
    for entry in listing:
        name = entry.get("value", "")
        if re.fullmatch(r"/Database/Item/DropRules/DropRules[A-Za-z0-9_]*_CN\.xml", name):
            if entry.tag != "item" or entry.get("type") != "resource":
                raise ValueError("invalid_include")
            paths.append(name.removeprefix("/Database/"))
    if len(paths) != 7 or len(set(paths)) != 7:
        raise ValueError("unexpected_settlement_include_count")
    return paths


def file_report(root, relative):
    result = {"name": relative}
    try:
        path, size = regular(root, relative)
        with path.open("rb") as source:
            raw = source.read(MAX_BYTES + 1)
        if len(raw) != size:
            raise ValueError("size_changed_while_reading")
        result.update(size=size, sha256=hashlib.sha256(raw).hexdigest(), status="found_unverified_content")
    except FileNotFoundError:
        result["status"] = "missing"
    except ValueError as error:
        result["status"] = str(error)
    except OSError:
        result["status"] = "unreadable"
    return result


def survey(root):
    index = file_report(root, "DropRuleInfos.xml")
    report = dict(index=index, required=[], semantic_verified=False, startup_verified=False)
    if index["status"] != "found_unverified_content":
        return report, 2
    if index["sha256"] != INDEX_SHA256:
        index["status"] = "version_mismatch"
        return report, 2
    path, _ = regular(root, index["name"])
    with path.open("rb") as source:
        raw = source.read(MAX_BYTES + 1)
    if hashlib.sha256(raw).hexdigest() != INDEX_SHA256:
        index["status"] = "version_mismatch"
        return report, 2
    index["status"] = "matches_pinned_manifest"
    report["required"] = [file_report(root, name) for name in required(raw)]
    return report, 0 if all(row["status"] == "found_unverified_content" for row in report["required"]) else 3


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Locate exported CN settlement XML; metadata only.")
    parser.add_argument("database_dir", type=Path, help="explicit exported Resource/Common/Database folder")
    args = parser.parse_args()
    try:
        report, code = survey(args.database_dir.resolve(strict=True))
    except (OSError, ValueError, ElementTree.ParseError):
        report, code = dict(status="unreadable_root_or_manifest", semantic_verified=False), 2
    print(json.dumps(report, indent=2, sort_keys=True))
    raise SystemExit(code)
