"""【模块职责】统一启动本地 p9_workshop 子进程、解析回环端口并在退出时排空与回收。
【上下游】由五个 Phase 18 浏览器脚本调用；复用 p18_perf_operator_browser.ReadyPort 读取端口。
【不变量】后台持续排空子进程输出且不留存日志；异常退出时保留主异常并避免向已退出进程发信号。
【修改指南】保持与 p9_workshop.py 的 --port 0 启动协议一致，不改动既有脚本的 CLI 与断言。
"""

from contextlib import contextmanager
import os
from pathlib import Path
import signal
import subprocess
import sys

TOOLS_DIR = Path(__file__).resolve().parents[1]
ROOT = TOOLS_DIR.parent
WORKSHOP_SCRIPT = ROOT / "model_viewer_upgrade/p9_workshop.py"
READY_PATTERN = r"Open http://127[.]0[.]0[.]1:([0-9]{1,5})(?:\s|/|$)"

if str(TOOLS_DIR) not in sys.path:
    sys.path.append(str(TOOLS_DIR))
from p18_perf_operator_browser import ReadyPort


@contextmanager
def finish_after(cleanup):
    try:
        yield
    except BaseException as primary:
        try:
            cleanup()
        except Exception as secondary:
            primary.add_note(
                f"Additional cleanup failure: {type(secondary).__name__}: {secondary}"
            )
        raise
    else:
        cleanup()


def workshop_env():
    paths = [str(ROOT), str(WORKSHOP_SCRIPT.parent), os.environ.get("PYTHONPATH", "")]
    return dict(
        os.environ,
        PYTHONPATH=os.pathsep.join(filter(None, paths)),
        PYTHONUTF8="1",
    )


def stop_workshop(proc, timeout):
    if proc.poll() is not None:
        proc.wait()
        return
    try:
        if os.name == "nt":
            proc.terminate()
        else:
            proc.send_signal(signal.SIGINT)
    except ProcessLookupError:
        proc.wait()
        return
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()


@contextmanager
def open_workshop(
    extra_args=(),
    *,
    label="local workshop",
    ready_timeout=45,
    stop_timeout=2,
):
    cmd = [
        sys.executable,
        "-u",
        str(WORKSHOP_SCRIPT),
        "--port",
        "0",
        *(str(arg) for arg in extra_args),
    ]
    proc = subprocess.Popen(
        cmd,
        env=workshop_env(),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        encoding="utf8",
        errors="replace",
    )
    ready = ReadyPort(proc.stdout, READY_PATTERN, label)
    with finish_after(ready.joined), finish_after(lambda: stop_workshop(proc, stop_timeout)):
        port = ready.wait(ready_timeout)
        yield f"http://127.0.0.1:{port}"
