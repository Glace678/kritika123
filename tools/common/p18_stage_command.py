"""原始 Stage 明文缓存的统一 CLI：预读不是授权走位；缺失地图体不加载、也不伪造。"""

from pathlib import Path


def bake(a):
    from .p18_stage_bake import build

    return build(a.source, a.cache, a.incremental)


def query(a):
    from .p18_stage_store import Store, sha
    from .p18_stage_index import hint, inventory

    with Store(a.cache) as s:
        if a.mode == "inventory":
            return inventory(s.meta)
        if a.mode == "read":
            if not a.key:
                raise ValueError("读取需要 --key")
            data = s.read(a.key)
            return {
                "native_xml_bytes": len(data),
                "sha256": sha(data),
                "changed_source": False,
            }
        if not all((a.stage, a.sector, a.gate)):
            raise ValueError("提示需要 --stage、--sector、--gate")
        ans = hint(s.meta, a.stage, a.sector, a.gate, *a.position, *a.velocity)
        seen = set()
        n = 0
        for dest in ans["declared_destinations"]:
            for k in dest["stage_xml"]:
                if k not in seen:
                    n += len(s.read(k))
                    seen.add(k)
        return {**ans, "warmed_xml": len(seen), "warmed_bytes": n}


def color_run(a):
    from .p18_color_mip import run

    return run(a)


def color_command(c):
    p = c.add_parser(
        "color-mip", help="给一张独立 sRGB BC1/2/3 DDS 补完整 Kaiser Mip；不动原图"
    )
    for n in ("source", "encoder", "output"):
        p.add_argument("--" + n, required=True, type=Path)
    p.add_argument("--encoder-sha", required=True)
    p.add_argument("--assume-srgb", action="store_true")
    p.set_defaults(run=color_run)


def command(p):
    color_command(p)
    b = p.add_parser(
        "stage-cache-bake",
        help="单独缓存普通 Stage XML，按 SHA 增量、字典 Zstd 与 64KiB 分组",
    )
    b.add_argument("--source", type=Path, required=True)
    b.add_argument("--cache", type=Path, required=True)
    b.add_argument("--incremental", action="store_true")
    b.set_defaults(run=bake)
    q = p.add_parser(
        "stage-stream", help="读回原始普通 XML；从声明的门选择下段预读，不改变移动判断"
    )
    q.add_argument("mode", choices=("inventory", "read", "hint"))
    q.add_argument("--cache", type=Path, required=True)
    q.add_argument("--key")
    q.add_argument("--stage")
    q.add_argument("--sector")
    q.add_argument("--gate")
    q.add_argument("--position", nargs=2, type=float, default=(0, 0))
    q.add_argument("--velocity", nargs=2, type=float, default=(1, 0))
    q.set_defaults(run=query)
