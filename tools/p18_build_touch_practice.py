#!/usr/bin/env python3
"""【模块职责】从清楚列出的自有 Java/网页源码构建离线 Android 练习 APK。
【上游入口与下游输出】显式传 Android SDK、DEX 与签包工具；输出新目录中的调试 APK 和证据。
【线程模型与不变量】Java 堆 2GiB、D8 两线程；一次性测试密钥不写入源码、输出或备份。
【安全修改指南】构建练习应用，不改其他 APK。正式上架与签名须使用维护者自己的独立流程。
"""

import argparse
from common import p18_mobile_table
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import tempfile
import zipfile

TREE = Path(__file__).resolve().parents[1] / "cross_platform_runtimes"
ANDROID = TREE / "android/input/practice"
WEB = TREE / "mobile/touch_practice"
ASSETS = (
    "index.html",
    "style.css",
    "layout.js",
    "gestures.js",
    "paint.js",
    "practice.js",
    "tier-data.js",
    "host.js",
)
PKG = "org.jfzr.p18.practice"


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def call(command, env):
    return subprocess.run(
        [str(x) for x in command],
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        env=env,
        check=True,
    ).stdout


def options():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    for name in ("jdk", "android-jar", "d8-jar", "aapt", "zipalign", "apksigner-jar", "apksig-jar", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    return parser.parse_args()


def dex(args, tmp, env):
    classes = tmp / "classes"
    classes.mkdir()
    java = args.jdk / "bin"
    source = sorted((ANDROID / "src/org/jfzr/p18/practice").glob("*.java"))
    if len(source) != 4:
        raise ValueError("explicit Android source count changed")
    call(
        [
            java / "javac",
            "--release",
            "8",
            "-encoding",
            "UTF-8",
            "-cp",
            args.android_jar,
            "-d",
            classes,
            *source,
        ],
        env,
    )
    jar = tmp / "input.jar"
    call([java / "jar", "cf", jar, "-C", classes, "."], env)
    call(
        [
            java / "java",
            "-cp",
            args.d8_jar,
            "com.android.tools.r8.D8",
            "--min-api",
            "23",
            "--thread-count",
            "2",
            "--lib",
            args.android_jar,
            "--output",
            tmp,
            jar,
        ],
        env,
    )
    return len(list(classes.rglob("*.class")))


def package(args, tmp, env):
    data = tmp / "assets" / "touch_practice"
    data.mkdir(parents=True)
    if (WEB / "tier-data.js").read_text(encoding="utf8") != p18_mobile_table.render():
        raise ValueError("bundled mobile target table differs from the sixteen source XML files")
    for name in ASSETS:
        shutil.copyfile(WEB / name, data / name)
    unsigned = tmp / "unsigned.apk"
    call(
        [
            args.aapt,
            "package",
            "-M",
            ANDROID / "AndroidManifest.xml",
            "-I",
            args.android_jar,
            "-A",
            data.parent,
            "-F",
            unsigned,
        ],
        env,
    )
    with zipfile.ZipFile(unsigned, "a") as out:
        out.write(tmp / "classes.dex", "classes.dex", zipfile.ZIP_DEFLATED)
    aligned = tmp / "aligned.apk"
    call([args.zipalign, "4", unsigned, aligned], env)
    return aligned


def sign(args, tmp, aligned, apk, env):
    java = args.jdk / "bin"
    key = tmp / "session.p12"
    env["P18_TEMP_PASS"] = secrets.token_urlsafe(30)
    call(
        [
            java / "keytool",
            "-genkeypair",
            "-noprompt",
            "-keystore",
            key,
            "-storetype",
            "PKCS12",
            "-storepass:env",
            "P18_TEMP_PASS",
            "-keypass:env",
            "P18_TEMP_PASS",
            "-alias",
            "p18practice",
            "-keyalg",
            "RSA",
            "-keysize",
            "3072",
            "-validity",
            "180",
            "-dname",
            "CN=Phase18 Offline Practice Temporary Debug",
        ],
        env,
    )
    cp = os.pathsep.join([str(args.apksigner_jar), str(args.apksig_jar)])
    signer = [java / "java", "-cp", cp, "com.android.apksigner.ApkSignerTool"]
    call(
        signer
        + [
            "sign",
            "--ks",
            key,
            "--ks-key-alias",
            "p18practice",
            "--ks-pass",
            "env:P18_TEMP_PASS",
            "--v4-signing-enabled",
            "false",
            "--out",
            apk,
            aligned,
        ],
        env,
    )
    return call(signer + ["verify", "--verbose", "--print-certs", apk], env)


def audit(args, apk, signature, env):
    if "Verified using v2 scheme (APK Signature Scheme v2): true" not in signature:
        raise ValueError("v2 signature not independently verified")
    call([args.zipalign, "-c", "4", apk], env)
    meta = call([args.aapt, "dump", "badging", apk], env)
    permissions = call([args.aapt, "dump", "permissions", apk], env)
    if (
        "package: name='" + PKG + "'" not in meta
        or "sdkVersion:'23'" not in meta
        or "targetSdkVersion:'34'" not in meta
    ):
        raise ValueError("unexpected APK identity or minSdk")
    if (
        "launchable-activity: name='" + PKG + ".PracticeActivity'" not in meta
        or "uses-permission" in permissions
    ):
        raise ValueError("package must launch own activity and request no permissions")
    with zipfile.ZipFile(apk) as archive:
        members = {n for n in archive.namelist() if n.startswith("assets/")}
        expected = {"assets/touch_practice/" + n for n in ASSETS}
        if members != expected or "classes.dex" not in archive.namelist():
            raise ValueError("incomplete APK payload")
        for name in ASSETS:
            if archive.read("assets/touch_practice/" + name) != (WEB / name).read_bytes():
                raise ValueError("packaged touch source differs: " + name)
        return len(archive.read("classes.dex"))


def build(args):
    if args.out.exists():
        raise ValueError("output must be a fresh directory")
    env = dict(os.environ, JAVA_TOOL_OPTIONS="-Xmx2g")
    with tempfile.TemporaryDirectory(dir=args.out.parent) as work:
        tmp = Path(work)
        out = tmp / "publish"
        out.mkdir()
        classes = dex(args, tmp, env)
        apk = out / "p18-touch-practice-debug.apk"
        aligned = package(args, tmp, env)
        verified = sign(args, tmp, aligned, apk, env)
        dex_bytes = audit(args, apk, verified, env)
        report = {
            "package": PKG,
            "compile_api": 34,
            "min_api": 23,
            "target_api": 34,
            "java_classes": classes,
            "dex_bytes": dex_bytes,
            "assets": len(ASSETS),
            "requested_permissions": [],
            "zipaligned": True,
            "apk_signature": "temporary debug, verified v2",
            "bytes": apk.stat().st_size,
            "sha256": sha(apk),
            "android_jar_sha256": sha(args.android_jar),
            "d8_jar_sha256": sha(args.d8_jar),
            "scope": "cross-built on Linux; not installed or run on Android",
        }
        (out / "build.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf8")
        out.rename(args.out)
        return report


if __name__ == "__main__":
    try:
        print(json.dumps(build(options())))
    except subprocess.CalledProcessError as error:
        raise SystemExit(error.stdout[-3500:]) from error
