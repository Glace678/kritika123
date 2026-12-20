"""【模块职责】限制作者LOD收缩只能合并相同完整骨权重的楔点。
【上游入口与下游输出】沿用8维QEM和拓扑守卫，向 Blender 提供原权重不变的低模。
【线程模型与不变量】同一进程渐进简化；既有锁边、UV和法线判据继续生效。
【安全修改指南】不同权重一律拒绝；不可用几何近邻补齐或猜测角色的绑定。
"""
import numpy as np

from .qem8 import QEM8


class ConstantSkinQEM(QEM8):
    def plan(self, candidate):
        collapse = super().plan(candidate)
        if collapse is None:
            return None
        for source, destination in collapse.partners.items():
            if not np.array_equal(self.weights[source], self.weights[destination]):
                self.rejections["differentSkinWeights"] += 1
                return None
        return collapse

    def seam_weights(self, candidate, partners):
        # Every allowed destination already has the exact full vector; do not round-trip
        # through blend/normalization, even for non-dyadic author weights.
        return {}
