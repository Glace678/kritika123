# Main.swf 的城镇与养成事件图谱

输入为原始 CWS v8，SHA-256 `fead4f58e99b058c25e9f40940a92f62a96581d32d8795ff9f60644959e62d21`。只读解码 **668,019** 个非 End 动作及 **1,855** 个导出符号。在此版本中，客户端宿主桥接并不要求每个面板都有名为 `fscommand` 的字符串：目标面板常通过 `utils.ProtocolUtil` 间接调用 `ExternalInterface`。

[机器可读图谱](SCALEFORM_UI_EVENT_GRAPH.json)：1,025 个候选面板相关调用点、259 条有协议类和方法绑定依据的“UI 调用点 → 实现调用点”边。不同面板分类可重叠，不宜相加。458 个宿主相关位置中 456 个静态事件名可读；228 个位置还可读出宿主载荷参数数。不把注册调用的三个入参当成回调参数数。

## 怎么读证据

每个 ID 是**解压后**的 SWF 偏移，不是压缩文件偏移，也不是 native 协议号。关联依据：`ExportAssets` 的 ID 对应 `DoInitAction`；被赋给成员的函数绑定方法名；同一基本块内跟踪寄存器、常量、参数逆序、数组构造与接收方。前置遍历找出跳转目标，分支合流清空不确定值。只把接收方已证实的调用记成宿主边，单独出现在常量池的词不算证据。

- `host.wrapper.requestProtocol` 是 AS2 包装器调用；如可读则记录调用的事件名与包装器 arity，不把它猜成 native 包字段。
- `host.wrapper.callExternalInterface` 的第二个参数若可追到字面构造的数组，则数组第一项是名称，其余是宿主载荷。包装器自身的 AVM 入参个数另列。
- `host.callback_registration` 的方向相反，是注册供宿主回调 AS2 的名字，不是客户端发送操作。`ui.listener` 与 `ui.dispatch` 是内部 UI 事件。
- `ui.protocol_method` 只在已解析的 `external.<Class>.getInstance()` 接收方上建立。方法名绑定能与实现位置对应时才加跨类边。面板标签按导出名/事件/函数识别，比“点击一定执行此处”的结论弱。
- 两个关键实现位置：`0x28e1c8` 显示 `ProtocolUtil.requestProtocol → callExternalInterface`；`0x28e544` 显示后者转发至 `flash.external.ExternalInterface.call.apply`。例：`MailBoxPopup.loadXml@0x2d9be → MailProtocol.Mail_RequestList@0x408db3`。两端的接收方和绑定相符，不是只凭同名词推断。
- 本输入没有 FrameLabel 或 PlaceObject 标记。可以核验组件的**导出类路径**、接收方和初始化帧，不能从主文件得出真实显示树实例路径、鼠标点击或帧标签，缺失一律为 `null`。合成夹具另行覆盖包含命名实例和帧标签的影片。未见 GetURL/GetURL2/FSCommand2，不宣称实际用户按键触发了 fscommand。

## 代表性调用点

下表的 “?” 仅表示动态宿主载荷不可在该点唯一还原。回调事件虽可命名，仍不代表相应控件在该局游戏中已成功绑定。

|界面|静态符号（位置）|包装器/注册实参数 / 宿主载荷数|
|---|---|---|
|强化|ItemProtocol.RequestEnhance `0x4c963`|4 / ?|
|分解|InventoryProtocol.Inv_RequestDisassembly `0x1879d`|2 / 2|
|铁匠制作|ShopProtocol.Shop_GetCraftItems `0x2a0246`；InventoryProtocol.Inv_RequestCraft `0x1871c`|2 / 4；2 / 3|
|商店回购|ShopProtocol.Shop_RequestRebuyItem `0x2a03ae`|2 / 1|
|邮箱|MailProtocol.Mail_RequestGetAttachments `0x408e81`；Mail_RequestRemove `0x408eea`|2 / 1；2 / 1|
|点券商城|CashShop_RequestPurchaseProduct `0x292342`；CashShop_RequestMoveToInventory `0x292bd7`|4 / ?；4 / ?|
|时装染色|ItemProtocol.RequestAvatarDye `0x4d448`|4 / ?|
|技能学习/洗点|SkillProtocol.Shop_RequestLearnMultiple `0x107e63`；注册 ResetSkillResult `0x10603a`|2 / 2；3 / ?（注册）|
|副本/混沌之塔|StageMapProtocol.RequestChaosTowerStageStart `0x2520fe`；RequestChaosTowerConfirm `0x251c25`|2 / 1；4 / ?|

## 重建

```console
python tools/analyze-main-swf-as2.py --self-test
python tools/analyze-main-swf-as2.py --swf /offline/Main.swf --graph-json full.json
python tools/analyze-main-swf-as2.py --swf /offline/Main.swf --compact --graph-json compact.json
```

紧凑 JSON 中 `sites` 的各列对应 `columns`；`symbol_index_columns` 列是零基 `symbols` 索引，`panel_bitset` 为 `panels_by_bit` 的位掩码。去掉 `--compact` 可直接逐行按键名读。两种格式均只输出有限的静态名字及关系，不导出电影、字节码、函数正文或协议字节布局。
