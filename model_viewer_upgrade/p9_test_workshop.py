# 【模块职责】检验骨骼工坊的回环 HTTP 守卫、GLB 出口和 Node 姿态逻辑。
# 【上游入口与下游输出】启动 p9_workshop.server，向 /sample、/audit、/export 等发送夹具，再调用 p9_view.js。
# 【线程模型与不变量】HTTP 后台线程用临时回环端口，关闭后等待回收；不声称真实 GPU 光栅结果。
# 【安全修改指南（供人类与轻量 AI 阅读）】修改路由或模型契约时运行 python3 model_viewer_upgrade/p9_test_workshop.py。
import json
import http.client
import subprocess
import threading
from contextlib import ExitStack, redirect_stderr
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory, TemporaryFile
from unittest.mock import patch
import p9_workshop
import sys
from p9_workshop import server, ROOT


def test_failed_close():
    class MotionCapture:
        def __init__(self, target):
            self.target = target

        def close(self):
            self.target.close()
            raise OSError("test capture could not write its last frame")

    with ExitStack() as files:
        app = server()
        motion, timebox, host = [files.enter_context(TemporaryFile()) for _ in range(3)]
        app.p18_motion = MotionCapture(motion)
        app.p18_timebox = timebox
        app.p18_sparring = host
        try:
            app.server_close()
        except OSError as error:
            assert "last frame" in str(error)
        else:
            raise AssertionError("original motion error was lost")
        assert motion.closed and timebox.closed and host.closed, "later workshop owners were not closed"
        assert app.socket.fileno() == -1, "workshop listener remained open"


def test_partial_startup():
    with TemporaryDirectory() as temp, TemporaryFile() as shore:
        missing = str(Path(temp) / "absent-atlas")
        argv = ["p9_workshop.py", "--p18-shore", "controlled-owner", "test",
                "--p18-stage-atlas", missing, missing]
        def open_shore(app, config):
            app.p18_shore = shore
        with ExitStack() as changes:
            changes.enter_context(patch.object(sys, "argv", argv))
            changes.enter_context(redirect_stderr(StringIO()))
            changes.enter_context(patch.object(p9_workshop.p18_shore_view, "attach", open_shore))
            try:
                p9_workshop.main()
            except SystemExit as result:
                assert result.code == 2
            else:
                raise AssertionError("invalid atlas unexpectedly started")
        assert shore.closed, "shore resource leaked when the next component could not start"


def test():
    with server() as httpd:
        t = threading.Thread(target=httpd.serve_forever, daemon=True)
        t.start()

        def ask(route, payload=None, expect=200, extra=None):
            conn = http.client.HTTPConnection("127.0.0.1", httpd.server_port, timeout=6)
            headers = {"Content-Type": "application/json"}
            headers.update(extra or {})
            conn.request("GET" if payload is None else "POST", route, payload, headers)
            response = conn.getresponse()
            data = response.read()
            assert response.status == expect, (response.status, route)
            conn.close()
            return data

        try:
            assert b"view.js" in ask("/")
            assert b"webgl" in ask("/view.js")
            ask("/unlisted", expect=404)
            ask("/sample", extra={"Host": "other.invalid"}, expect=403)
            ask("/audit", b"{}", expect=422)
            ask("/audit", b"{}", expect=415, extra={"Content-Type": "text/plain"})
            doc = ask("/sample")
            assert json.loads(ask("/audit", doc))["report"]["bones"] == 2
            assert ask("/export", doc).startswith(b"glTF")
            js = """
              const doc=JSON.parse(require('fs').readFileSync(0,'utf8'));
              const {pose,Ripple}=require('./p9_view.js');
              const u=pose(doc,0,1),v=pose(doc,.5,1);
              const wave = new Ripple();
              wave.impulse(.5, .5);
              for (let index = 0; index < 30; index++) {
                  wave.step();
              }
              if(u.length!==96||Math.abs(v.at(-1)[0]-u.at(-1)[0])<.3 ||
                 wave.a.filter(x=>Math.abs(x)>.001).length<100||!wave.a.every(Number.isFinite))process.exit(1);
              console.log('PASS Node: 32 triangles, animated joint movement, ripple propagation');
            """
            subprocess.run(["node", "-e", js], input=doc, cwd=ROOT, check=True)
            print("PASS 8 HTTP/JSON/GLB checks; no GPU rasterization claim")
        finally:
            httpd.shutdown()
            t.join()


if __name__ == "__main__":
    test_failed_close()
    test_partial_startup()
    test()
