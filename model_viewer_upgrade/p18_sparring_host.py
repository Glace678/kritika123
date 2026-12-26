"""【模块职责】只在维护者显式启用时，拉起一份校验过的本机 Java 道场。
【上下游】命令行给 JDK、双仓构建、固定依赖和有独立摘要的私有索引；网页只能发教学事件。
【线程模型与不变量】单 JVM 拥有单调 20 Hz 时钟，查询不增拍；浏览器不可指定命令、文件或服务器。
【修改指南】更换固定依赖先对照仓库；不连接原版客户端或登录，不向外发送索引、账号或状态。
"""

import hashlib
import json
import os
from pathlib import Path
from queue import Empty, Full, Queue
import subprocess
import sys
import tempfile
from threading import Lock, Thread

LIBRARIES = {
    "sqlite-jdbc-3.46.0.0.jar": "e697df15be3f95219d80773c5f1002030e33e932adda186c1c86fd51df6691a9",
    "slf4j-api-2.0.13.jar": "e7c2a48e8515ba1f49fa637d57b4e2f590b3f5bd97407ac699c3aa5efb1204a9",
}
LIMIT = 1024 * 1024


def options(parser):
    parser.add_argument(
        "--p18-dojo",
        nargs=6,
        metavar=("JAVA", "SERVER_JAR", "JAR_SHA256", "LIB_DIR", "NPC_INDEX", "INDEX_SHA256"),
        help="启动自有 20Hz 道场；使用固定依赖、独立核对的游戏资料派生索引和本地服务器构建",
    )


def checked(path, expected, limit):
    path = Path(path)
    if path.is_symlink() or not path.is_file() or not 0 < path.stat().st_size <= limit:
        raise ValueError("invalid local dojo artifact")
    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if digest != expected:
        raise ValueError("local dojo artifact differs from its independent SHA-256")
    return path.resolve()


def start(raw):
    if raw is None:
        return None
    cmd, jar, jar_sha, lib_dir, index, index_sha = raw
    java = Path(cmd).resolve()
    if java.name not in ("java", "java.exe") or not java.is_file() or not os.access(java, os.X_OK):
        raise ValueError("a local executable JDK java is required")
    libs = [checked(Path(lib_dir) / k, v, 32 * LIMIT) for k, v in LIBRARIES.items()]
    jar = checked(jar, jar_sha, 64 * LIMIT)
    index = checked(index, index_sha, 16 * LIMIT)
    cp = os.pathsep.join(str(x) for x in [jar, *libs])
    command = [str(java), "-cp", cp, "org.jfzr.feature.dojo.ClockedSparring", str(index), index_sha]
    # The owner reports an ordinary three-second queue expiry before the pipe watchdog.
    host = Host(command, reply_timeout=6)
    try:
        if host.call("info")["host"] != "p18-clocked-dojo-v1":
            raise ValueError("unexpected local practice host")
    except (OSError, ValueError, RuntimeError, KeyError):
        host.close()
        raise
    return host


class Host:
    def __init__(self, command, encoding="ascii", *, reply_timeout=3):
        self.encoding = encoding
        self.reply_timeout = reply_timeout
        self.work = tempfile.TemporaryDirectory(prefix="p18-practice-")
        self.lock = Lock()
        self.queue = Queue(maxsize=2)
        self.closed = False
        env = {
            "PATH": str(Path(command[0]).parent),
            "JAVA_TOOL_OPTIONS": "-Xmx2g",
            "HOME": self.work.name,
            "TMPDIR": self.work.name,
            "LANG": "C.UTF-8",
        }
        if sys.platform == "win32":
            env["SYSTEMROOT"] = os.environ.get("SYSTEMROOT", "")
            env["TMP"] = env["TEMP"] = self.work.name
        try:
            self.proc = subprocess.Popen(
                command,
                cwd=self.work.name,
                env=env,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                bufsize=64 * 1024,
            )
        except OSError:
            self.work.cleanup()
            raise
        self.reader = Thread(target=self.consume, name="p18-practice-standard-output", daemon=True)
        self.reader.start()

    def consume(self):
        try:
            for line in iter(lambda: self.proc.stdout.readline(LIMIT + 1), b""):
                if len(line) > LIMIT:
                    raise ValueError("oversized local practice message")
                self.queue.put_nowait(json.loads(line))
        except (ValueError, OSError, Full):
            self.proc.terminate()
        finally:
            try:
                self.queue.put_nowait(None)
            except Full:
                self.proc.terminate()

    def call(self, line):
        with self.lock:
            if self.closed or self.proc.poll() is not None:
                raise RuntimeError("local dojo is not running")
            self.proc.stdin.write((line + "\n").encode(self.encoding))
            self.proc.stdin.flush()
            try:
                reply = self.queue.get(timeout=self.reply_timeout)
            except Empty as error:
                self.proc.terminate()
                raise RuntimeError("local practice host timed out") from error
            if reply is None:
                raise RuntimeError("local practice host exited")
            if not reply.get("ok"):
                message = reply.get("error", "local practice command was rejected")
                if reply.get("retryable") is True:
                    raise RuntimeError(message)
                raise ValueError(message)
            return reply["value"]

    def close(self):
        if self.closed:
            return
        self.closed = True
        if self.proc.poll() is None:
            self.proc.terminate()
        try:
            self.proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(timeout=2)
        self.proc.stdin.close()
        self.proc.stdout.close()
        self.reader.join(timeout=1)
        self.work.cleanup()
