"""【职责】调度 WinForms 和真实 Edge 十秒倒带、最后足部帧的验收。
【输入输出】配对新构建及本次隔离目录 → 分门禁的观察结果。
【不变量】不降低 CSP、不改原客户端、不用模拟代替真实窗口。
【复核】逐项对照保存值、分支和截图摘要。"""

from hashlib import sha256
import json
from pathlib import Path
import os
import shutil

SOURCE = "fb2757ff812c6cc18d942aba7e9f9acfb3d921fd2d4ccafd5fdf47bb90aaa50e"


def attach_observation(run, message):
    gate = run.status["W09"]
    gate["rewind_and_ik"] = message
    run.save()


def time_room(run):
    if run.quick:
        return
    track = run.root / "p22-validation/public-gait-private/motion_capture_walk.trc"
    if not track.is_file():
        attach_observation(run, "not run: fixed public gait fixture absent")
        return
    if sha256(track.read_bytes()).hexdigest() != SOURCE:
        attach_observation(run, "not run: public gait fixture digest differs")
        return
    target = run.out / "time-room"
    target.mkdir()
    edge = Path(os.environ["ProgramFiles(x86)"]) / "Microsoft/Edge/Application/msedge.exe"
    command = run.python(
        run.client / "tools/p18_timebox_browser.py",
        "--out",
        target,
        "--native",
        run.out / "native/ground.dll",
        "--track",
        track,
        "--source-sha",
        SOURCE,
        "--java",
        shutil.which("java") or "java",
        "--jar",
        run.out / "java/server.jar",
        "--libs",
        run.server / "app/lib",
        "--chromium",
        edge,
    )
    if not run.step("W09", "time-room-ui", command, 140):
        attach_observation(run, "failed: normal browser entry did not finish")
        return
    result = json.loads((target / "browser.json").read_text(encoding="utf8"))
    png = target / "timebox-room.png"
    good = (
        result["home_link"]
        and "已存 600 帧" in result["saved"]
        and result["requested_rewind_seconds"] == 10
        and "分叉 1" in result["branch"]
        and result["display_arrays"] == [6, 6]
        and "源帧 238" in result["foot"]
        and "steps" in result["foot"]
        and sha256(png.read_bytes()).hexdigest() == result["sha256"]
    )
    attach_observation(run, {"verified": bool(good), "observed": result})


def launcher_ui(run):
    if run.quick:
        return
    cli = run.client / "tools/win22_launcher_matrix.py"
    exe = run.out / "KritikaLauncher.exe"
    observed = []
    for name, extra in (("minimal", []), ("all-audio", ["--audio", "--background-20"])):
        dst = run.out / ("settings-" + name)
        cmd = run.python(cli, "--launcher", exe, "--output", dst, *extra)
        if not run.step("W04", "settings-" + name, cmd, 75):
            run.mark("W04", "failed", "An owned real settings window did not complete.")
            break
        observed.append(json.loads((dst / "settings-result.json").read_text(encoding="utf8")))
    else:
        run.mark(
            "W04",
            "partial",
            {
                "verified_synthetic_configurations": observed,
                "not_covered": "Entire advanced feature library or in-game application.",
            },
        )
    dst = run.out / "launcher-restore"
    cmd = run.python(run.client / "tools/win22_launcher_restore.py", "--launcher", exe, "--output", dst)
    ok = run.step("W06", "launcher-restore", cmd, 90)
    run.mark(
        "W06",
        "partial" if ok else "failed",
        "Actual CMD plus two marked components only; not the full client.",
    )
