# 【模块职责】为本轮实际请求建离线 CHD 包，不递归打包未被引用的目录。
# 【上游入口与下游输出】preload 子命令给出关卡队列、全局队列与只读资源根；先验证可用子集，再发布到新的缓存目录。
# 【线程模型与不变量】构建在读队列之前完成，保留缺失计数，绝不往素材目录回写。
# 【安全修改指南（供人类与轻量 AI 阅读）】测试新路径、重复目录、缺主地图、源码变化。禁止把本地预热包加入版本库。

from collections import defaultdict
from pathlib import Path
import sys

from p9_turbo_v5_mapload_compiler import PRIVATE_TYPES, asset_index
from zenith_actor_tables import actor_table
from zenith_map_depot import merge
from zenith_preload_sdb import require


def output_folder(path, roots):
    require(not path.exists() and not path.is_symlink(), "new cache directory required")
    folder = path.parent.resolve(strict=True)
    require(folder.is_dir(), "missing cache parent")
    for source in roots:
        if source is not None:
            root = source.resolve(strict=True)
            require(not folder.is_relative_to(root), "cache may not be written inside a source root")


def link_stage(plan, index, wanted, graph):
    initial_maps = plan.maps & plan.entry
    require(initial_maps and initial_maps <= index.keys(), "entry terrain unavailable")
    active = (plan.entry | plan.later) & index.keys()
    wanted.update(active)
    for terrain in sorted(plan.maps & active):
        graph[terrain].update(active - {terrain})


def subset(requested, common, assets, maps=None):
    index, _, _ = asset_index(assets, PRIVATE_TYPES | {".xml"})
    merge(index, maps)
    wanted = common & index.keys()
    graph = defaultdict(set)
    for plan in requested.values():
        link_stage(plan, index, wanted, graph)
    require(0 < len(wanted) <= 20000, "request set exceeds local cache contract")
    files = {}
    for key in sorted(wanted):
        if key.endswith(".xml"):
            require(actor_table(key), "unsupported XML asset")
        files[key] = index[key]
    return files, graph


def build_cache(args, requested, common):
    sources = (args.resource, args.actors, args.class_xml, args.preview_out, args.sdb)
    output_folder(args.cache, (*sources, getattr(args, "map_depot", None)))
    files, graph = subset(requested, common, args.resource, getattr(args, "map_inputs", None))
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    try:
        from kritika_client_toolkit.fast_streaming.chd_pack import stage_pack
    finally:
        sys.path.pop(0)
    limit = getattr(args, "cache_block_limit", None)
    return stage_pack(files, graph, args.cache, args.build_cache, block_limit=limit)
