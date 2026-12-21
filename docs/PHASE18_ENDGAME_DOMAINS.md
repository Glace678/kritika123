# 终局与生活业务拆分：接口、SQL 和真实验证的边界

这次从两条已在用的 Java 路径移走九个内聚业务所有者，不改变原协议、数据库定义或时钟。**原始固定对照**是服务端 `8263da69fd9d90fba2dab191c703e2751486f7c3`。旧角色、时间或账户输入没有由客户端取代。旧对外入口仍可用。

|入口或领域|拆前→现在（物理行）|从哪里改|
|---|---|---|
|Phase9Endgame|612→289|对既有调用者保留构造、端口、已确认角色和事务|
|Phase9Expansion|968→321|将已解析的本地动作交到相应领域|
|收藏/力量/家园/市场|新增 70 / 135 / 156 / 134|Phase9CollectionActivities、Phase9ForceActivities、Phase9HomesteadActivities、Phase9MarketActivities|
|宠物种植/城镇/外观纹章/魂石/卡片|新增 182 / 101 / 116 / 188 / 195|Phase9WirePetGarden、Phase9WireTown、Phase9WireEquipmentCollections、Phase9WireSoulInventory、Phase9WireCardCollection|

**静态比对：**两个旧入口的 35 + 4 个既有非私有方法及构造签名全部保留（统计不包含私有方法或新内部帮助函数）。195 次常量串（171 种，合并纯常量字符串拼接）的多重集一致，包含原 SQL 与错误消息；68 次十六进制常量（45 种）多重集一致。复核工具 `tools/p18_endgame_parity.py --server . --baseline 上述40位提交`。两个旧文件 AST 原有 2 处超长文件、3 个过深函数、2 个超长函数、1 处不合门禁的文件头。重排后的 **11 份生产 Java 源**均为零条，不代表双仓全量 lint 已过。

**运行状态：**本柱唯一一次完整 JDK 编译发现，五处可变参数调用缺少原 `Phase9Expansion.text` 所有者前缀。五处已分别在宠物种植、卡片、外观纹章领域修正。为守住单柱只编译一次，本检查点**没有**把静态修复冒认为编译成功或新旧运行一致。已备好同行为测试类，覆盖双角色全新隔离数据库的种植、重复向同一槽喂食、收获、市场采购、持久化、工单、魂石与外观；下一项独立模块的统一构建再运行。未测试原引擎、真实玩家或物理设备。

**原版种植表（直接授权明文）：**DBList 唯一 PlantInfoPath 指定 PlantInfo_CN.xml，80,980 B，SHA-256 `130ef54d447909352df0159f6eb89f4947661fec61ce6efd2006feb86a047c9d`。13 个不同原 ID、65 行等级、39 行普通奖励、6 项收藏，原全局普通 1 槽、付费 2 槽。保留拼写 `Plnat_Piyoko_Yellow`。现有旧兼容逻辑“300 秒、喂食每份缩短 15 秒、收获 P9_Essence”等不因此变成原表数值，本次不按它们发放原版奖励。
