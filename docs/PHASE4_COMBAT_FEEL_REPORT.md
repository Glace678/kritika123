# 四期 Track 2：客户端打击感阶段报告

## 范围与证据

基线 `Glace678/kritika123@bf520632c75f9ebabb5ca3af13e35c7cda045848`。原始输入为用户私下提供的 `kritika-combat-feel-and-physics.zip`，已先读 `README_MANIFEST.md`；SHA-256 为 `b07ac986660bbf7b35eb6c41def251fdf4725f257c5bd623b6b7dbaf9588771a`。没有上传原始游戏资产，没有改动 Formula、systemconfig 或 fast_overlay。

这是阶段实现，不是整项验收完成声明。所有下述数字来自 Linux 实跑；没有声称 Windows 已可视验收、零眩晕或全部职业操作手感通过。

## 已实现

- `build-combat-feel-overlay.py` 提供 build/apply/rollback；原 Resource 不写入。XML 仅按字节跨度改目标 value，保留 UTF-16LE BOM、换行、未改字段和注释。
- 32 份动作表、55 组动作命令的静态审计。名称分层是建议标签，不把动作名猜测当成命中框或冷却证明。
- 只对已逐项核实的 `Thief.xml / WolfDownAttack_End → Dash → FastRun` 起始窗口作 0.70→0.67 秒调整；未改命中框、技能倍率、位移距离或冷却。其他职业保持原动作表字节。
- 共享顿帧状态保留原绑定/解绑清理，将不停重触发的停顿变为有上限的四档 duration cap（25/44/62/80 ms），恢复两种原速度后进入 60 ms 冷却。仍以原状态参数计算时间；不是删除受击逻辑或无敌。
- 34 个 CameraShake 按原幅度分四档，数量 7/9/11/7；限制增益和频率、保留距离。原数据只有 Amplitude/Frequency/Distance，工具拒绝编造 duration 或 envelope 属性。
- 五难度 AI 常量采用可审计规则。原函数 `Random() > idleActionChance` 才选择待机，因此提高该阈值实际减少待机，不能只按变量名猜效果。规则没有删除原攻击前摇或重写伤害公式。
- SHA-256 清单、路径所有权白名单、输入漂移拒绝、幂等构建、安装备份、可重复回滚和已改用户文件拒绝覆盖。断电后的旧/新混合状态也可用备份重放恢复；不声称多文件系统操作具备单一 OS 原子提交。

## 实跑结果

| 项目 | 实际结果 |
|---|---|
| Python 原资料与构建/安装/回滚测试 | 7/7 通过 |
| 原版 Lua 5.1 脚本语法 | 1,716/1,716 通过，官方 Lua 5.1.5 |
| 顿帧实际生成代码的生命周期 | 25/60/144/240 更新频率及多次触发、冷却、解绑恢复通过 |
| 五难度 AI | 执行原 AI_TypeBlocks_ChangeAttackAction，确定性宿主通过 |
| 输出文件 | 37 个本地覆盖文件，原资源哈希不变 |
| 原动作时间区间 | 16,230 对；原表已有 4 个空值和 2 个反向区间，原样保留并披露，没有伪造为全表严格单调 |
| CameraShake 原生终点归零 | 未证明，不计通过 |
| Windows 视觉、输入延迟和连招实玩 | 未测 |

复现：

```sh
python tools/test-combat-feel.py --resource "$OWNER_RESOURCE" --lua "$LUA51" --luac "$LUAC51"
python tools/build-combat-feel-overlay.py build --resource "$OWNER_RESOURCE" --overlay "$LOCAL_OVERLAY"
python tools/build-combat-feel-overlay.py apply --game-root "$OWNER_GAME" --overlay "$LOCAL_OVERLAY"
python tools/build-combat-feel-overlay.py rollback --game-root "$OWNER_GAME" --backup "$RETURNED_BACKUP"
```

这套安装器与基础覆盖包分开；不要把其 `Resource` 输出塞进 Git。不同覆盖包若对同一路径采用不同原始哈希，应先回滚旧覆盖再重新构建，而不是强制通过校验。

## 仍未完成

1. 原生 CameraShake/CameraMove 的结束时归零、拉近回弹需要引擎回调证据或 Windows 真机记录；现有三字段不足以证明。不能用自写数学曲线假冒客户端已应用。
2. 32 份动作表已审计，但除一条已核实窗口外未对所有技能取消窗口逐项校准；名称分类未全部对照客户端真实技能语义。
3. 新共享顿帧状态与五难度常量已测，未完整执行 1,716 个脚本所依赖的全部客户端状态/怪物 AI 宿主逻辑，不能把语法通过说成全行为通过。
4. 未做全职业真实连段、浮空、Boss 转阶段和体感比较。不开“原任务全部完成”的声明。
