# 【模块职责】仅在新建的外部目录编译可选 CRC32C 扩展，检查本机分派与标量输出；不安装、不下载。
# 【上游入口与下游输出】上游为本仓 chd_crc.cpp 与当前 Python 开发头，输出可显式加入 PYTHONPATH 的命名空间目录。
# 【线程模型与不变量】固定使用系统 C++ 编译器及仓内源码，不修改工作树或解释器。测试失败不生成验证收据。
# 【安全修改指南（供人类与轻量 AI 阅读）】用当前 CPython 的开发头和导入库构建；无扩展时仍逐字节校验。不要把扩展写入游戏或系统目录。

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
    if sys.platform not in ("win32", "linux") or not compiler or not suffix:
        raise RuntimeError("optional native build needs Windows or Linux CPython and g++")
    out.mkdir(mode=0o700)
    folder = out / relative
    folder.mkdir(parents=True)
    library = folder / ("_zenith_crc" + suffix)
    include = sysconfig.get_paths()["include"]
    if not (Path(include) / "Python.h").is_file():
        raise RuntimeError("missing CPython development headers")
    flags = ["-std=c++17", "-O3", "-Wall", "-Wextra", "-Werror", "-shared"]
    links = []
    if sys.platform == "win32":
        # Link the running interpreter, not a similarly named Python bundled with MinGW.
        version = f"{sys.version_info.major}{sys.version_info.minor}"
        import_lib = Path(sys.base_prefix) / "libs" / f"python{version}.lib"
        if not import_lib.is_file():
            raise RuntimeError(f"missing CPython import library: {import_lib}")
        links = [str(import_lib), "-static", "-s", "-Wl,--disable-auto-image-base,--dynamicbase,--no-insert-timestamp"]
    else:
        flags.append("-fPIC")
    command = [compiler, *flags, "-I", include, str(source), *links, "-o", str(library)]
    subprocess.run(command, check=True)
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
