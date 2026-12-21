"""中央 CLI 的独立几何入口，只选择自有道具与指定本机动态库。"""


def run(args):
    from .p18_prop_section import bind, exhibition

    lib = bind(*args.library)
    result = exhibition(lib, args.angle, args.depth)
    return dict(
        source=result["source"],
        steps=result["steps"],
        pieces=[
            {
                k: v
                for k, v in p.items()
                if k in ("center", "inertia", "volume", "holes", "cap_area", "euler")
            }
            for p in result["pieces"]
        ],
    )


def command(commands):
    p = commands.add_parser(
        "prop-section", help="原创带孔展板的闭合剖面、质心、惯量与 UV"
    )
    p.add_argument("--library", nargs=2, required=True, metavar=("LIB", "SHA256"))
    p.add_argument("--angle", type=int, default=15)
    p.add_argument("--depth", type=int, choices=(1, 2, 3), default=1)
    p.set_defaults(run=run)
