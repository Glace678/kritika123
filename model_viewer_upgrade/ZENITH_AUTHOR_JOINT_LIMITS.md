# 作者 LOD 的关节转角校验

`tools/zenith_blender_asset.py --rigged-lod --workshop-lod-pose` 接受原来的
`zenith-author-lod-rigid-v1` 或 `zenith-author-lod-timed-rigid-v1` 描述。
仍需选择同一作者网格和绑定数据，并传入各自的准确 SHA-256。
可选增加 `"jointAngleLimitsDegrees": [0, 30]`。数值与原 `boneIds` 顺序一一
对应，允许范围 0–180 度。例如锁定第一骨的旋转，第二骨可相对绑定中性姿态转 30 度；
这个选项不限制平移、不推断旋转轴或骨骼层级，也不是原版人物的关节元数据。

静态离散姿势依据各自刚性输入检查。带时钟的姿势还检查连续最短弧；
若两端单看合法、途中却必须经过 180 度，仍拒绝整个导出。工具报告
超限骨 ID 和转角，不钳位、不改作者输入、不另造一个通过的动作。
省略此字段时，之前已支持的作者包和姿势工作流保持原行为。
