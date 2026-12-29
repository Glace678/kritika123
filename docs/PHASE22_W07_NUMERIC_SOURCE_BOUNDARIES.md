# W07 数值拒收边界（CP144 定向核对）

以下三份明文的 SHA-256 均与 CP138 全量编译的逐文件回执一致，本次再次读取相同字段。未修改原件或放宽类型规则。

| 来源 | 原字段的问题 | 为什么不能自动修复 |
| --- | --- | --- |
| GuildCompetitionInfo.xml | 签名 int2 的第二个分量为 99,999,999,999 | 不能以有符号 32 位整数无损保存；钳制、取模和改变字段类型都会更改含义。 |
| Rg08Boss_BlackWidow_Br.xml | 浮点播放时间含有非数值尾部 | 只消费合法前缀会丢弃原文，不能证明作者预期的数值。 |
| Bg02Boss_RyviusProjectile.xml | float3 有一个空分量且分隔符数量异常 | 无证据指定哪个分量应删除或补零。 |

这不是一次新全目录验收，也不能用三个反例推出其余所有拒收项不可修。本阶段不启动原版客户端；需要可信的更正数据或明确的字段约定后再重测。

## 后续有独立原生证据的窄范围恢复（CP220–CP221）

CP144 的上述历史判断保留。后来两项满足了它提出的可信证明条件：

- 105 个精确原始类中的 `RotationDown_Z_CW/PlayTime` 原本为空。每个对应原始 ActionList 静态行均按 class ID 与 counted action ID 唯一匹配；在唯一的下一动作 DownEnd 的同一邻接位置观察到 float32 正零。420 个同位置、同类的显式控制分别支持 -1 和 0.1。原始完整 SHA-256 绑定在 `sbf4_native_action_values.py`；104 份只含这一问题的原始文件已经通过定向正式 CLI 的持久化与独立回读，与显式 0 的输出逐字节相同。第 105 份 AncientAngel 仍有另一个不合法整数，整文件仍然拒收；Tutorial_Stone 未找到对应原生证据，继续拒收。
- `Rg08Boss_BlackWidow_Br.xml` 的具体 `Counter_Attack/PlayTime` 原作者字段含 `0.05wwww`。后来三个精确同类原始控制确认同一邻接 float32 位模式为 0.05。只对完整原文件 SHA 匹配的精确动作恢复 0.05；CP221 实际定向持久化、独立读回与显式 0.05 的输出完全相同。前述 104 份文件重新编译的 SHA 全部保持。既有 numeric source、CLI、roundtrip、manifest 和 source contract 回归通过。

不允许为任意空数值、非法尾缀或相似结构采用上述值。任何原文件修改都必须重获独立证据，无法匹配的原始字节仍按严格源审查拒收。GuildCompetitionInfo 与 Bg02Boss_RyviusProjectile 的先前拒收原因并未消除。本节报告已实际完成的定向原文件验证，不将其当成全量 W07 已通过；完整模式的总量以冻结、写完的正式控制器回执为准。
