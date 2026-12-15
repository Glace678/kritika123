# 【模块职责】检验骨骼工坊的回环 HTTP 守卫、GLB 出口和 Node 姿态逻辑。
# 【上游入口与下游输出】启动 p9_workshop.server，向 /sample、/audit、/export 等发送夹具，再调用 p9_view.js。
# 【线程模型与不变量】HTTP 后台线程用临时回环端口，关闭后等待回收；不声称真实 GPU 光栅结果。
# 【安全修改指南（供人类与轻量 AI 阅读）】修改路由或模型契约时运行 python3 model_viewer_upgrade/p9_test_workshop.py。
import json
import http.client
import subprocess
import threading
import sys
from p9_workshop import server, ROOT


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
    test()
