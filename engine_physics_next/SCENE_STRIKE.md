# 原创本地互动场景：接触破碎与主动关节反馈

这是原生物理 CLI 的原创互动模式，不改默认演示、原游戏协议、商业模型或玩家资料。
柱子是按给定半轴正交裁出来的 CVT（3 次 Lloyd 迭代），不是原版石柱网格。
场景按原房间的 120 Hz 速率推进；输入为同一坐标系下的局部动画轨迹。

    {"seed":6326,"pillar":{"center":[6.4,1.5,6.4],"half":[0.30,0.80,0.28]},
     "frames":[null,null,{"from":[5,1.5,6.4],"to":[7.5,1.5,6.4],"impulse":10},null]}

在仓库根目录用 Python 执行：

    python3 -B tools/zenith_physics.py scene-strike --library "$LOCAL_ULTRA_LIB" --input scene.json --output result.json

frames 返回实际接触帧。kind 0 是无接触，1 是柱接触，2 是角色关节，3 是保守推进未裁决。
较早的未裁决不会落成更晚的接触或破碎。低冲量可以接触柱体但不会让它破碎。
柱接触达到破碎门槛时，shards 给出有向闭合局部网格、世界位姿、邻接和体积。
关节接触时，最早命中反馈按父关节到接触点的力臂与实际轨迹冲量叉乘进入原有关节积分；
omega 和 rotation 是该拍积分后的数值。仅本模式关闭旧演示的定时破裂和定时姿态脉冲。
曾经使用的 slice-room 默认演示保持原样。

kpu_room_bind_pillar、kpu_room_drive_swing 和 kpu_room_read_swing 是追加的本地 Ultra C ABI；
不改 kpu_register_v1、旧快照前缀、旧默认快照长度或网络包。
启用互动房的快照另有版本 5 尾段；这里没有实现原版游戏房间加载地图和回放此尾段。

回归要同时提供本轮与此前可信的本地原生库：

    python3 -B tools/zenith_physics_tests/scene_strike_check.py "$LOCAL_ULTRA_LIB" "$PREVIOUS_ULTRA_LIB"

正反方向对照检查同一关节，三角面体积独立重算。本结果不等于原版石柱/冰雕、真正网络房间、
Windows 效果、客户端原动画刀路或整项 GV-29 的最终验收。
