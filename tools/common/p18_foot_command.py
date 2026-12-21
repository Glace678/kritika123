"""命令行只检查显式固定的非战斗步态素材与本地显示库。"""


def run(a):
    from .p18_foot_lab import FootLab

    lab = FootLab(*a.library, *a.source)
    return {"source": lab.metadata(), "pose": lab.sample(a.row, a.surface)}


def command(p):
    c = p.add_parser("foot-lab", help="公开非战斗标记在屈膝坡面/台阶上的显示层观察")
    c.add_argument("--library", nargs=2, required=True, metavar=("LIB", "SHA"))
    c.add_argument("--source", nargs=2, required=True, metavar=("TRC", "SHA"))
    c.add_argument("--row", type=int, default=0)
    c.add_argument("--surface", choices=("ramp", "steps", "flat"), default="ramp")
    c.set_defaults(run=run)
