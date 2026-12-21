# 原版怪物决策底座：真实登记、几何与选招，不伪造攻击时窗

## 这一版可做什么

从《疾风之刃》1.5.93 原版 `DBList.xml` 出发，按 `NpcList.xml` 和 `NamedNpcList.xml` 的精确路径逐行保留怪物标识、原始行号、品阶、视野、身形半径/高度、动作表 ID、默认动作、距离条件与带概率动作的原顺序。所有来源用原路径和 SHA 标记，同名不能互相覆盖。两仓原有 `tools/kritika_ctl.py` 新增 `codex-npcs`；服务端有可调用的 `StockNpcDecisionBook` 和只读命令 `StockNpcInspector`。整个过程不会执行 NPC AI 脚本或写角色资料。

只读输入是用户授权的 10,292,129 字节明文资源小包，SHA-256 `514cbc0d1e2f2347dc1dffcf790d01a58aba9f1e6673eec71faba9d8a2b0747b`。不解开完整游戏分片。本文和两个公开代码仓库均不含原版 XML、动作资源、角色记录或私有索引。

| 项目 | 本次实际结果 |
| --- | --- |
| 原版注册 | 普通 NPC 列表 139、命名 NPC 列表 65，共 204 个不同文件，全为精确同名、均成功解析。所读 NPC XML 共 56,493,172 B（压缩包逐文件读取）。 |
| 原版对象 | 4,976 条类型为 `Apple::Sdb::Npc` 的行，4,973 个不同 ID；另有 537 条命名怪物。5,513 行中有 3,600 行同时明确提供视野、半径、高度。系统不会给缺失者编造数据。三个原版 ID 各有两行，不修改原件，也不从中任选一个。 |
| 决策数据 | 2,914 个明确类型的距离条件；5,837 个带原始动作 ID 和权重的选择，1,324 个不同 ID。这里的距离是**选招条件**，不是攻击半径；权重不是命中率。 |
| 画面/量表 | 保留 18 个已注册范围外观标识、4 个霸体显示条目及 1 个韧性配置标识。它们本身不能说明某怪采用哪条，也不能推出破霸帧或伤害。 |
| 动作与帧窗 | 原版 ActionList 2,776 条、SkillList 16 条。该明文小包没有这些已注册的 `/Database/Action/…` 行动文件实体；不将同文件名推测为明确别名，不把动作名当作命中窗口。**核实的原版攻击帧窗：0；不据此扣血。** |
| 工程验证 | Debian/JDK 21，两 CPU、2 GiB 堆，完整编译 680 源、1,652 类。一次 4.825 秒冒烟：独立 lxml XPath 逐行对照全部 204 个原文件的来源摘要，以及 5,513 条 NPC、2,914 个条件、5,837 个选招的字段与次序；在真正构建的 JAR 上查询三个不同 NPC、验证重复 ID 被拒绝。 |
| 私有派生索引 | SQLite 2,752,512 B，SHA-256 `5c01951316bd002df208ca520be9ac4a7fafeb3f6bf3d08d6de7d381df2d01bf`；带独立摘要、8 张无玩家表及固定 application_id；压缩存入私有恢复包。 |

例如，三个早期样本的原版视野均为 15、半径 0.4、高度 0.5，但单个选招条件分别为 5.5、2.8、8。这恰好说明不能粗暴地把同一族怪物写成一种行为，更不能把这三数解释为判定盒。真实硬件、游戏内怪物受击与房间战斗协议本轮都没有运行。

## 重跑和维护

在任一配对仓库中运行：

```text
python3 tools/kritika_ctl.py codex-npcs --archive <已获准的小型明文包> --expect-archive-sha256 <独立摘要> --output <未存在的私有索引.sqlite>
java -cp <server.jar和app/lib下的JDBC等依赖> org.jfzr.feature.dojo.StockNpcInspector <索引.sqlite> <独立索引摘要> Goblin GoblinInfantry GoblinThrower
```

同名可显式传 `NPC:/Database/NpcList/…/原始文件.xml`；只接受精确原版行，若指定来源里仍有两个同名行则拒绝。索引结构、来源读取、CLI 分别在客户端 `tools/common/p18_npc_{rows,sources,codex}.py`；Java 读取在服务器 `feature/dojo/StockNpcDecisionBook.java`。数据库连接按只读、不可变方式打开。报表不代表已完成第 28 柱、G57/G58 或实体设备测量。
