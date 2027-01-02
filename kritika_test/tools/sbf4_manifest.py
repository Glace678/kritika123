# 【模块职责】全量SBF4的逐文件回执持久化与已验目录发布。
# 【上下游】compile_sbf4先独立回读，随后调用收据与目录发布。
# 【不变量】不覆盖外部回执；回执失败只回滚刚发布且身份相符的自有目录。
# 【复核】原注册CLI与manifest门禁覆盖并发冲突、I/O失败、已发布回执清理提示。
from collections import Counter
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
import tempfile


def consumed_source_tree(rows):
    """Identify bytes actually processed, not an instantaneous snapshot of a live directory."""
    fields = [(row["path"], row["source_bytes"], row["source_sha256"])
              for row in rows if "source_sha256" in row]
    missing = len(rows) - len(fields)
    digest = None
    if not missing:
        canonical = json.dumps(sorted(fields), ensure_ascii=False, separators=(",", ":"))
        digest = sha256(canonical.encode("utf8")).hexdigest()
    return {"format": "relative-path,source-bytes,source-sha256/v1",
            "files": len(rows), "unreadable": missing, "sha256": digest}


def save_batch_receipt(path, rows, published, final_errors=()):
    if path is None:
        return
    totals = Counter(row["status"] for row in rows)
    report = {
        "schema": "sbf4-persisted-batch-v1",
        "scope": "Reopened flushed staging file; independent typed readback; not a power-loss or cold-disk proof.",
        "published_complete_overlay": published,
        "consumed_source_tree": consumed_source_tree(rows),
        "counts": dict(totals),
        "entries": sorted(rows, key=lambda row: row["path"]),
    }
    if final_errors:
        report["final_readback_errors"] = list(final_errors)
    publish_new_json(path, report)


def publish_new_json(path, report, *, indent=None, newline="\n"):
    """Publish a complete new file; a failed write must not occupy the operator's output path."""
    options = {"ensure_ascii": False, "indent": indent}
    if indent is None:
        options["separators"] = (",", ":")
    temp = None
    linked = False
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf8", newline=newline,
                                         dir=path.parent, prefix=".proof-", delete=False) as out:
            temp = Path(out.name)
            # json.dump writes many small tokens. Use the buffered text stream directly.
            json.dump(report, out.file, **options)
            out.write("\n")
            out.flush()
            os.fsync(out.fileno())
        os.link(temp, path)
        linked = True
    finally:
        cleanup_receipt_temp(temp, linked)


def cleanup_receipt_temp(temp, linked):
    if temp is None:
        return
    try:
        temp.unlink(missing_ok=True)
    except OSError as error:
        if not linked:
            raise
        print(f"Receipt published; temporary cleanup failed: {error}", file=sys.stderr)


def publish_verified_overlay(staged, destination, receipt, rows):
    if destination.exists():
        raise ValueError("overlay destination appeared during staging")
    identity = staged.stat()
    os.rename(staged, destination)
    try:
        save_batch_receipt(receipt, rows, True)
    except OSError as error:
        # Roll back only this freshly published directory, never another caller's output.
        if not os.path.samestat(identity, destination.stat()):
            raise OSError("receipt failed and published overlay changed; no rollback") from error
        os.rename(destination, staged)
        raise
