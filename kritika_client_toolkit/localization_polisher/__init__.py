# 【模块职责】生成仅供本机使用的差量语言覆盖文件；不在线安装、不发布游戏资产。
# 【上游入口与下游输出】工具包 localization-polish 子命令读取简体中文配置，在新目录输出配置与核对回执。
# 【线程模型与不变量】新目录独占，先完整核验再公布文件；真实文本校验不等于屏幕可见性。
# 【安全修改指南（供人类与轻量 AI 阅读）】有未解决疑点须保留非零判定，不把标点或数值猜为玩家实际应见文本。

from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from .direct import Direct
from . import flash, labels, typography
from .evidence import controls
from .polish import Polish

SOURCE = "FontConfig_zh-Hans.txt"


def register(commands):
    flash.register(commands)
    typography.register(commands)
    parser = commands.add_parser("localization-polish", help="Offline Hans review, never edits inputs")
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--new-root", required=True, type=Path)
    parser.add_argument("--inline-xml", action="store_true", help="Add reviewed exact XML aliases")
    parser.add_argument("--ui-swf", type=Path, help="Check the UI and add reviewed static labels only")
    parser.set_defaults(handler=command)


def publish(source, root, inline=False, ui=None):
    if source.name != SOURCE or not source.is_file() or source.is_symlink():
        raise ValueError("Use the original Chinese dictionary")
    if root.resolve().is_relative_to(source.resolve().parent):
        raise ValueError("Use an isolated output root")
    if source.stat().st_size != 35528943:
        raise ValueError("Unexpected dictionary length")
    root.mkdir(mode=0o700)
    with TemporaryDirectory(dir=root) as temp:
        backing = Path(temp) / SOURCE
        unknowns, proof = controls(source.parent)
        scanner = Polish(unknowns)
        direct = Direct()
        if inline:
            direct.load(source.parent)
        aliases, information = labels.include(ui, direct.translations)
        with source.open("rb") as src, backing.open("xb") as dst:
            report = scanner.scan(src, dst, aliases)
        if information:
            report["uiAliases"] = information
        report["inlineXml"] = direct.evidence()
        report["parallelSources"] = proof
        if sha256(backing.read_bytes()).hexdigest() != report["overlay"]:
            raise ValueError("Overlay readback mismatch")
        resource = root / "Resource" / "Common" / "Database"
        resource.mkdir(parents=True)
        path = resource / SOURCE
        if path.exists():
            raise FileExistsError(path)
        backing.rename(path)
    with (root / "counts.json").open("x", encoding="utf-8") as output:
        json.dump(report, output, sort_keys=True, indent=2)
        output.write("\n")
    return report


def command(args):
    report = publish(args.source, args.new_root, args.inline_xml, args.ui_swf)
    print("dictionary", report["entries"], report["overlay"])
    print("reviewed", dict(report["reviewedEdits"]), "remaining", dict(report["after"]))
    if any(report["after"].values()):
        return 1
    return 0
