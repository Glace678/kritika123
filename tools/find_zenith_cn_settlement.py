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
MAX_BYTES = 96 << 20
INDEX_MAX_BYTES = 24 << 20


def regular(root, relative):
    current = root
    parts = relative.split("/")
    if any(part in ("", ".", "..") or ":" in part or "\\" in part for part in parts):
        raise ValueError("invalid_relative_path")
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
        checksum = hashlib.sha256()
        with path.open("rb") as source:
            remaining = size
            while remaining:
                block = source.read(min(remaining, 1 << 18))
                if not block:
                    raise ValueError("size_changed_while_reading")
                remaining -= len(block)
                checksum.update(block)
            if source.read(1):
                raise ValueError("size_changed_while_reading")
        result.update(size=size, sha256=checksum.hexdigest(), status="found_unverified_content")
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
    path, size = regular(root, index["name"])
    if size > INDEX_MAX_BYTES:
        index["status"] = "file_size_outside_limit"
        return report, 2
    with path.open("rb") as source:
        raw = source.read(size + 1)
    if len(raw) != size or hashlib.sha256(raw).hexdigest() != INDEX_SHA256:
        index["status"] = "version_mismatch"
        return report, 2
    index["status"] = "matches_pinned_manifest"
    report["required"] = [file_report(root, name) for name in required(raw)]
    return report, 0 if all(row["status"] == "found_unverified_content" for row in report["required"]) else 3


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Locate exported CN settlement XML; metadata only.")
    parser.add_argument("database_dir", type=Path, help="explicit exported Resource/Common/Database folder")
    parser.add_argument("--phase14-original-data", action="store_true",
                        help="also locate the CN category file and three original quest reward IDs")
    args = parser.parse_args()
    try:
        report, code = survey(args.database_dir.resolve(strict=True))
    except (OSError, ValueError, ElementTree.ParseError):
        report, code = dict(status="unreadable_root_or_manifest", semantic_verified=False), 2
    if args.phase14_original_data:
        from zenith_cn_original_locator import survey_original

        try:
            report["phase14_original_data"] = survey_original(
                args.database_dir.resolve(strict=True), regular, file_report)
        except OSError:
            report["phase14_original_data"] = {"status": "unreadable_root", "authenticity_verified": False}
    print(json.dumps(report, indent=2, sort_keys=True))
    raise SystemExit(code)
