# 【职责】验证 .cmd 批处理头注释与字节编码契约，并串联 16 组命令头边界 Fuzz。
# 【入口】参数是待测仓库的 tools 路径；直接调用 readability_phase18.limits，tree_sitter 可用时交叉校验。
# 【不变量】纯 ASCII 四行 rem CRLF 样本零违规；中文非 ASCII、不足四行头或缺 rem 前缀必被拦截。
# 【复核】变更后运行 cmd_header_contract.py 与 unittest 均需全绿退出 0，不放松既有字节契约。
import argparse
import importlib.util
from pathlib import Path
import sys

TESTS_DIR = Path(__file__).resolve().parent
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

import test_l186_cmd_header_fuzz  # noqa: E402


def inputs():
    english = ["Purpose", "Inputs", "Guarantees", "Maintenance"]
    chinese = ["模块职责", "输入输出", "运行不变量", "维护复核"]
    samples = [
        ("ascii.cmd", ["rem " + heading for heading in english] + ["@echo off", "exit /b 0"]),
        ("chinese.cmd", ["rem " + heading for heading in chinese] + ["@echo off", "exit /b 0"]),
        ("short_header.cmd", ["rem " + heading for heading in english[:3]] + ["@echo off", "exit /b 0"]),
        ("no_rem_prefix.cmd", english + ["@echo off", "exit /b 0"]),
        (
            "non_ascii_body.cmd",
            ["rem " + heading for heading in english] + ["@echo off", "echo 中文", "exit /b 0"],
        ),
    ]
    for name, lines in samples:
        yield name, ("\r\n".join(lines) + "\r\n").encode("utf-8")


def _assert_contract_counts(counts_by_path):
    expected = {
        "ascii.cmd": (0, 0),
        "chinese.cmd": (1, 0),
        "short_header.cmd": (0, 1),
        "no_rem_prefix.cmd": (0, 1),
        "non_ascii_body.cmd": (1, 0),
    }
    for name, pair in expected.items():
        counts = counts_by_path[name]
        actual = (counts["platform_bytes"], counts["missing_chinese_header"])
        assert actual == pair, f"{name}: expected {pair}, got {actual}"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tools", type=Path)
    args = parser.parse_args()
    sys.path.insert(0, str(args.tools.resolve(strict=True)))
    import readability_phase18

    sample_map = dict(inputs())
    direct_counts = {
        name: test_l186_cmd_header_fuzz.evaluate_cmd_bytes(name, raw, readability_phase18.limits)
        for name, raw in sample_map.items()
    }
    _assert_contract_counts(direct_counts)

    cross_checked = False
    if importlib.util.find_spec("tree_sitter") is not None:
        from readability_lint import scan

        scan_counts = {
            name: info["counts"] for name, info in scan(sample_map)["by_path"].items()
        }
        _assert_contract_counts(scan_counts)
        cross_checked = True

    fuzz_count = test_l186_cmd_header_fuzz.run_all()
    print(
        f"cmd_header_contract ok: ascii=(0,0), chinese=(1,0), negatives=3, "
        f"fuzz={fuzz_count}, tree_sitter_cross_check={cross_checked}"
    )


if __name__ == "__main__":
    main()
