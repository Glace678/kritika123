"""【职责】保存 PCM 与几何射线共用的墙体和绑定约定。
【上下游】两个自有声学入口读取同一材质、顶点顺序或 ctypes 函数签名。
【不变量】开放场景不含三角形，墙体始终由同一个实体的两片三角形组成。
【修改指南】仅测几何不需音频依赖；更改材质或顶点后，对照两入口的原生输出。"""

MATS = {"stone": 0, "wood": 1, "metal": 2, "water": 3, "air": 4}


def wall(name):
    if name == "open" or name in ("above", "below"):
        return (), ()
    mat = MATS.get(name, 0)
    return ((0, -2, 0), (0, 2, 0), (0, 2, 8), (0, -2, 8)), ((0, 1, 2, 0, mat), (0, 2, 3, 0, mat))


def pointers(fn, result, args):
    fn.restype = result
    fn.argtypes = args
    return fn
