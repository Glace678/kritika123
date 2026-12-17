# 【模块职责】仅在新建的外部目录编译可选 CRC32C 扩展，检查本机分派与标量输出；不安装、不下载。
# 【上游入口与下游输出】上游为本仓 chd_crc.cpp 与当前 Python 开发头，输出可显式加入 PYTHONPATH 的命名空间目录。
# 【线程模型与不变量】固定使用系统 C++ 编译器及仓内源码，不修改工作树或解释器。测试失败不生成验证收据。
# 【安全修改指南（供人类与轻量 AI 阅读）】在可用的 Linux CPython 环境执行本工具；无扩展仍可使用原版校验。Windows 目标需独立验证。

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import sysconfig


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def build(out):
    tools = Path(__file__).resolve().parent
    repo = tools.parent
    relative = Path("kritika_client_toolkit/fast_streaming")
    source = repo / relative / "chd_crc.cpp"
    if out.resolve().is_relative_to(repo) or out.exists() or out.is_symlink():
        raise ValueError("expected a new directory outside the source tree")
    compiler = shutil.which("g++")
    suffix = sysconfig.get_config_var("EXT_SUFFIX")
    if sys.platform != "linux" or not compiler or not suffix:
        raise RuntimeError("optional native build needs Linux and g++")
    out.mkdir(mode=0o700)
    folder = out / relative
    folder.mkdir(parents=True)
    library = folder / ("_zenith_crc" + suffix)
    include = sysconfig.get_paths()["include"]
    if not (Path(include) / "Python.h").is_file():
        raise RuntimeError("missing CPython development headers")
    command = [compiler, "-std=c++17", "-O3", "-Wall", "-Wextra", "-Werror", "-fPIC", "-shared"]
    subprocess.run([*command, "-I", include, str(source), "-o", str(library)], check=True)
    env = dict(os.environ, PYTHONPATH=os.pathsep.join(map(str, [out.resolve(), repo])))
    test = tools / "test_zenith_crc.py"
    checked = subprocess.check_output([sys.executable, "-B", str(test), "--native"], env=env)
    result = json.loads(checked)
    result.update(cpp=sha(source), module=sha(library), test=sha(test))
    result["reference"] = sha(repo / relative / "chd_hash.py")
    result["hash_header"] = sha(source.with_name("chd_hash.hpp"))
    with (out / "verified.json").open("x", encoding="utf-8") as f:
        json.dump(result, f, sort_keys=True)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    print(json.dumps(build(parser.parse_args().output)))
