# 【模块职责】限制编译时未消费的进程批次，同时按原XML顺序发布完整逐文件回执。
# 【上游入口与下游输出】compile_sbf4传给工作者原文件/目标路径；返回既有成功失败计数。
# 【线程模型与不变量】两文件一批、最多两个进程，顺序与原map一致；不截断回执或忽略异常。
# 【安全修改指南（供人类与轻量 AI 阅读）】真实进程池注册回归必须测到未消费提交上限，并独立回读原产物。
from collections import deque
from concurrent.futures import ProcessPoolExecutor
from functools import partial
from itertools import islice
import sys


def apply_chunk(worker, chunk):
    return [worker(job) for job in chunk]


def ordered_records(pool, worker, jobs, workers):
    chunks = iter(jobs[index:index + 2] for index in range(0, len(jobs), 2))
    pending = deque()
    for chunk in islice(chunks, workers * 2):
        pending.append((chunk, pool.submit(apply_chunk, worker, chunk)))
    while pending:
        chunk, future = pending.popleft()
        records = future.result()
        following = next(chunks, None)
        if following is not None:
            pending.append((following, pool.submit(apply_chunk, worker, following)))
        yield from zip(chunk, records, strict=True)


def job_records(worker, jobs, workers):
    if workers == 1:
        for job in jobs:
            yield job, worker(job)
        return
    with ProcessPoolExecutor(max_workers=workers) as pool:
        yield from ordered_records(pool, worker, jobs, workers)


def run_jobs(worker, jobs, workers: int, root=None, rows=None) -> int:
    ok = fail = raw_bytes = result_bytes = 0
    compile_one = partial(worker, catalog=root)
    for (src, _), record in job_records(compile_one, jobs, workers):
        if record["status"] == "failed":
            print(f"{src}: {record['reason']}", file=sys.stderr)
            fail += 1
        else:
            ok += 1
            raw_bytes += record["source_bytes"]
            result_bytes += record["binary_bytes"]
        if rows is not None:
            record["path"] = src.relative_to(root).as_posix()
            rows.append(record)
    print(f"Batch SBF4: ok={ok}, errors={fail}, {raw_bytes} -> {result_bytes} bytes")
    return int(fail != 0)
