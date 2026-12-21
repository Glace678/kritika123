# 【职责】通过两个最小真实输入展示既有 CMD 字节规则与中文头注释规则互斥。
# 【入口】参数是待测仓库的 tools 路径；直接调用原门禁，不使用自行实现的替代评分。
# 【不变量】两个例子都是相同的 CRLF 批处理入口，仅四行说明文字的编码取值不同。
# 【复核】这是不可同时满足的回归证据，不修改规则、减去违规数或宣布整个审计通过。
import argparse
from pathlib import Path
import sys


def inputs():
    english = ["Purpose", "Inputs", "Guarantees", "Maintenance"]
    chinese = ["模块职责", "输入输出", "运行不变量", "维护复核"]
    for name, headings in (("ascii", english), ("chinese", chinese)):
        lines = ["rem " + heading for heading in headings] + ["@echo off", "exit /b 0"]
        yield name + ".cmd", ("\r\n".join(lines) + "\r\n").encode("utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tools", type=Path)
    args = parser.parse_args()
    sys.path.insert(0, str(args.tools.resolve(strict=True)))
    from readability_lint import scan

    result = scan(dict(inputs()))["by_path"]
    ascii_counts = result["ascii.cmd"]["counts"]
    chinese_counts = result["chinese.cmd"]["counts"]
    assert (ascii_counts["platform_bytes"], ascii_counts["missing_chinese_header"]) == (0, 1)
    assert (chinese_counts["platform_bytes"], chinese_counts["missing_chinese_header"]) == (1, 0)
    print("existing lint: ASCII CRLF => header=1, bytes=0; Chinese CRLF => header=0, bytes=1")


if __name__ == "__main__":
    main()
