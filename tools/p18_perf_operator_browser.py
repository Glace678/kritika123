"""【职责】只用正常 Chromium 登录新建的测试操作员、读取控制台性能页，不复制或检查会话凭据。"""

import json, os, secrets, subprocess, tempfile
from pathlib import Path


class Operator:
    def __init__(self, java, classes, jar, lib):
        self.tmp = tempfile.TemporaryDirectory(prefix="p18-perf-authorized-ui-")
        self.once = secrets.token_urlsafe(28)
        paths = os.pathsep.join(
            (str(classes.resolve()), str(jar.resolve()), str(lib.resolve() / "*"))
        )
        args = [
            str(java.resolve()),
            "-XX:ActiveProcessorCount=2",
            "-cp",
            paths,
            "org.jfzr.runtime.p18.SelfPerfHttpWitness",
            str(Path(self.tmp.name) / "new.sqlite"),
        ]
        self.proc = subprocess.Popen(
            args,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
        )
        self.proc.stdin.write(self.once + "\n")
        self.proc.stdin.flush()

    def verify(self, browser):
        row = next(
            (x for x in self.proc.stdout if x.startswith("P26_LOCAL_BROWSER ")), None
        )
        if row is None:
            raise RuntimeError("isolated read-only operator fixture did not start")
        port = int(row.split()[1])
        url = "http://127.0.0.1:" + str(port)
        page = browser.new_page()
        page.set_default_timeout(1800)
        try:
            page.goto(url, wait_until="domcontentloaded")
            page.locator("#login input[name=user]").fill("operator")
            page.locator("#login input[name=password]").fill(self.once)
            with page.expect_response(
                lambda r: r.url == url + "/api/login", timeout=2000
            ) as login:
                page.locator("#login button").click()
            assert login.value.status == 200
            tab = page.get_by_role("button", name="性能遥测", exact=False)
            with page.expect_response(
                lambda r: r.url == url + "/api/view?view=telemetry", timeout=2200
            ) as view:
                tab.click()
            assert view.value.status == 200
            data = view.value.json()
            assert data["rows"][0]["source"] == "current_server_JVM"
            page.locator("#grid").filter(has_text="current_server_JVM").wait_for()
            return dict(
                ordinary_browser_form_login=200,
                operator_read=200,
                visible_table=True,
                write_access=False,
                actual_current_server_jvm=True,
                copied_session_tokens=False,
                real_accounts=0,
            )
        finally:
            page.close()

    def close(self):
        if self.proc.poll() is None:
            self.proc.stdin.write("stop\n")
            self.proc.stdin.flush()
            try:
                self.proc.wait(timeout=0.45)
            except subprocess.TimeoutExpired:
                self.proc.terminate()
                self.proc.wait(timeout=1)
        self.once = None
        self.tmp.cleanup()
