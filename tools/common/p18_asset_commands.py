"""【模块职责】连接资源烘焙、安装和已存在的硬件档位推荐到统一入口。
【上游入口与下游输出】只调用本版项目的本机实现；输出可独立复核的文件摘要与测量来源。
【线程模型与不变量】显式输入与新输出目录；推荐档位不等于目标设备已跑出帧率。
【安全修改指南】只安装项目资源集，绝不将旧版安装器及其中的启动配置接入此入口。
"""
from pathlib import Path
import subprocess
import sys
from . import p18_shaders, p18_stock_assets, p18_tuning_cli


def stock(args):
    if args.receipt is not None and (args.xml_source is None or args.audit_only):
        raise ValueError("--receipt is for a full --xml-source compilation")
    if args.xml_source is not None:
        if args.server_root is not None or args.compare_legacy_actions:
            raise ValueError("--server-root / --compare-legacy-actions belong to --stock-runtime")
        return xml_database(args)
    if args.audit_only or args.server_root is None:
        raise ValueError("--stock-runtime requires --server-root; --audit-only is for --xml-source")
    return p18_stock_assets.build(args.server_root, args.stock_runtime, args.output, args.compare_legacy_actions)


def xml_database(args):
    tools = Path(__file__).resolve().parents[2] / "kritika_test/tools"
    if args.audit_only:
        program = tools / "sbf4_audit.py"
        options = [args.xml_source, "--report", args.output]
        action = "audit"
    else:
        program = tools / "compile_sbf4.py"
        options = ["--batch", "--all-xml", args.xml_source, args.output]
        if args.receipt is not None:
            options.extend(["--receipt", args.receipt])
        action = "build"
    command = [sys.executable, str(program), "--jobs", str(args.jobs), *options]
    result = subprocess.run(command, check=False)
    return {"operation": action, "output": str(args.output), "exit_code": result.returncode}


def shaders(args):
    return p18_shaders.bake(args.output, args.dxc, args.spirv_val, args.spirv_cross)


def install(args):
    if args.apply and args.backup_root is None:
        raise ValueError("--apply requires --backup-root outside the game directory")
    return p18_shaders.install_package(
        args.game_root, args.package, args.manifest_sha256, args.backup_root, args.apply
    )


def tune(args):
    from zenith_mpc_hardware_tuner import probe_hardware, select_mpc_profile
    hw = probe_hardware()
    if args.vram_mb > 0:
        hw.update(vram_mb=args.vram_mb, vram_source="operator override")
    if args.cores > 0:
        hw.update(cpu_cores=args.cores, cpu_source="operator override")
    result = select_mpc_profile(hw)
    result.update(physical_benchmark=False, profile_applied=False)
    return p18_tuning_cli.append(result, hw, args)


def asset_commands(commands):
    build = commands.add_parser("build-turbo", help="构建原字节业务表及可寻址 SQLite 索引；从不改原版目录")
    inputs = build.add_mutually_exclusive_group(required=True)
    inputs.add_argument("--stock-runtime", type=Path)
    inputs.add_argument("--xml-source", type=Path, help="Database 明文目录；整库输出到全新覆盖目录")
    build.add_argument("--server-root", type=Path)
    build.add_argument("--receipt", type=Path, help="新的逐份写盘回读回执；放在源和输出目录外")
    build.add_argument("--audit-only", action="store_true", help="只读核验每份 XML，--output 为新的私有 JSON 明细")
    build.add_argument("--jobs", type=int, choices=(1, 2), default=2)
    build.add_argument("--output", required=True, type=Path)
    build.add_argument("--compare-legacy-actions", action="store_true", help="只读比较两份旧索引的数据覆盖，不执行旧工具")
    build.set_defaults(run=stock)

    bake = commands.add_parser("bake-shaders", help="把项目 HLSL 真实烘焙为 DXIL / SPIR-V / MSL 源码")
    bake.add_argument("--output", required=True, type=Path)
    for key in ("dxc", "spirv-val", "spirv-cross"):
        bake.add_argument("--" + key)
    bake.set_defaults(run=shaders)

    deploy = commands.add_parser("install", help="预览或安装经独立摘要确认的纯数据资产包；不改游戏保护或驱动")
    deploy.add_argument("--game-root", required=True, type=Path)
    deploy.add_argument("--package", required=True, type=Path)
    deploy.add_argument("--manifest-sha256", required=True)
    deploy.add_argument("--backup-root", type=Path)
    deploy.add_argument("--apply", action="store_true")
    deploy.set_defaults(run=install)

    hw = commands.add_parser("tune-hardware", help="只读探测并推荐真实存在的档位，标注未知值及手工覆盖")
    hw.add_argument("--vram-mb", type=int, default=0)
    hw.add_argument("--cores", type=int, default=0)
    p18_tuning_cli.options(hw)
    hw.set_defaults(run=tune)
