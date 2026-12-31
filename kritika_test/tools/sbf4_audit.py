# 【职责】逐份覆盖明文索引、可编译表和损坏输入，失败不阻止审计其余同批文件。
# 【输入输出】本地 Database → 独立回读的 SHA-256 明细与目录计数；不生成覆盖包。
# 【不变量】用正式编译器和回读器，最多二个进程；不修原文，不把失败列为跳过。
# 【修改指南】单独测试错误输入、扩展名大小写和错误计数；原生游戏验收另记。
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from hashlib import sha256
import json
import os
from pathlib import Path
from struct import error as StructError
import sys
from xml.etree.ElementTree import ParseError

from compile_sbf4 import InvalidSourceField, action_path, compile_xml_bytes, must_keep_xml, xml_paths
from sbf4_roundtrip_verify import InvalidSbf4, verify_bytes
from sbf4_schema import plain_document
from sbf4_work_queue import ordered_records
from sbf4_numeric_source import SourceReview


def inspect_plain(raw, record):
    try:
        plain_document(raw)
    except LookupError as error:  # Expat cannot decode the manifest's declared charset.
        return {**record, "status": "invalid_encoding", "error": type(error).__name__}
    return {**record, "status": "plain_xml"}


def inspect_one(request):
    root, relative = request
    record = {"path": relative.as_posix()}
    try:
        raw = (root / relative).read_bytes()
        record.update(source_sha256=sha256(raw).hexdigest(), source_bytes=len(raw))
        if must_keep_xml(relative):
            return inspect_plain(raw, record)
        is_action = action_path(relative)
        binary = compile_xml_bytes(raw, is_action=is_action)
        review = SourceReview()
        verify_bytes(raw, binary, is_action=is_action, source_review=review)
        status = "needs_source_contract" if review else "verified"
        record.update(status=status, binary_bytes=len(binary), binary_sha256=sha256(binary).hexdigest())
        if review.normalizations:
            record["numeric_normalizations"] = dict(review.normalizations)
        if review.type_normalizations:
            record["source_type_normalizations"] = dict(review.type_normalizations)
        if review:
            record["source_review"] = dict(sorted(review.items()))
            record["source_field_examples"] = review.examples
    except ParseError as error:
        record.update(status="invalid_xml", line=error.position[0], column=error.position[1])
    except UnicodeError as error:
        record.update(status="invalid_encoding", error=type(error).__name__)
    except InvalidSourceField as error:
        record.update(status="not_compiled", reason=str(error), source_field_location=error.location())
    except InvalidSbf4 as error:
        record.update(status="invalid_readback", reason=str(error))
    except (OSError, ValueError, OverflowError, StructError, RecursionError) as error:
        record.update(status="not_compiled", reason=str(error))
    return record


def audit(root, workers):
    root = root.resolve(strict=True)
    files = [(root, path.relative_to(root)) for path in xml_paths(root)]
    groups = defaultdict(Counter)
    totals = Counter()
    rows = []
    with ProcessPoolExecutor(max_workers=workers) as pool:
        for _, record in ordered_records(pool, inspect_one, files, workers):
            rows.append(record)
            directory = Path(record["path"]).parent.as_posix()
            groups[directory][record["status"]] += 1
            totals[record["status"]] += 1
    return {"input_count": len(files), "totals": totals, "directories": groups, "entries": rows}


def main():
    parser = argparse.ArgumentParser(description="Audit every source without creating an overlay")
    parser.add_argument("source", type=Path)
    parser.add_argument("--report", type=Path, required=True, help="new private JSON path, never overwritten")
    parser.add_argument("--jobs", type=int, choices=(1, 2), default=2)
    args = parser.parse_args()
    result = audit(args.source, args.jobs)
    fd = os.open(args.report, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as writer:
        json.dump(result, writer, ensure_ascii=False, indent=2)
        writer.write("\n")
    print(json.dumps({"input_count": result["input_count"], "totals": result["totals"]}, sort_keys=True))
    complete = result["totals"]["verified"] + result["totals"]["plain_xml"]
    return int(not result["input_count"] or complete != result["input_count"])


if __name__ == "__main__":
    sys.exit(main())
