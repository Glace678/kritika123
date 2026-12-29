# 五分钟定位，十分钟改对一处

这份手册写给第一次接手本项目的人。先选一个能重放的操作，只改一个行为，保留失败前的证据。
两仓路径分别以服务端或客户端仓库根目录为起点。目录规划和现有实现有差异时，以实际文件和调用关系为准。

**开始前**：记录两仓的提交、未提交差异与启用的选项。准备新的测试目录，不在游戏目录、正式数据库或原始备份上运行写操作。
看日志先找第一条失败，不要先改阈值或清掉失败记录。上行指玩家请求，下行指服务器回应；UID 指某个物品实例的唯一标识。

## 客户端：先看输入与输出，再动算法

以下路径从客户端仓根开始。先执行 `python -B -m kritika_client_toolkit -h`，
再用 `python -B -m kritika_client_toolkit 子命令 -h` 确认当前参数。凡是写结果的步骤，都使用空的隔离目录。
命令入口是 `kritika_client_toolkit/cli.py`，它将参数交给显式注册的处理函数；并非所有工具都在此注册。

| 职责与现存入口 | 最小修改步骤 | 失败时先查 |
|---|---|---|
| 归档与地图：`tools/zenith_map_depot.py`、`tools/zenith_build_ground.py`、`tools/zenith_stage_ground.py` | 先确认目录索引、成员长度和摘要，再跑 `stage-ground` 的定位与碰撞查询。保留无法唯一匹配的地名作为拒绝样本。 | 场景能读、门不通时，从 `tools/zenith_portal_trace.py` 回查目标门、扇区编号和服务器许可。不能用最近邻猜落点。 |
| 预加载：`kritika_client_toolkit/fast_streaming/`、`tools/zenith_preload_ahead.py` | 用 `preload` 先估算块大小；看 `chd_catalog.py` 的键与 `chd_blocks.py` 的数据。做精确预算及少一字节对照。 | 少一字节须拒绝且无半份缓存。相同输入的块、索引和键应逐字节相同。缓存命中不是实机首帧。 |
| 本地化：`kritika_client_toolkit/localization_polisher/` | `localization-polish` 只输出新目录；`localization-flash` 读取现有字形；`localization-typography` 检查完整轮廓与实际宽度。改字后逐条对照文本和格式占位。 | 文本相同仍出方块，先看 `outlines.py` 和 `typefaces.py`；用 `symbols.py` 与 `test_symbols.py` 核查原文和字体双证，不把原生方符号当坏字。静态轮廓存在不是运行时指定字体已生效。 |
| 角色与预览：`zenith/mesh/`、`model_viewer_upgrade/` | 网格调整先查 `partition.py` 分簇、`oct.py` 法线、`dqs.py` 蒙皮、`face.py` 面部数据；检查绑定和极端姿态。 | 分簇后核对顶点、骨数、UV 与边界一致性。用 `zenith.html` 的相同镜头做参考；预览不能代替原客户端。 |
| 光学：`zenith/optics/`、`tools/zenith_optics_oracle.py` | 改共享 `optics_math.hlsl` 后验证 `rig_pixels.hlsl` 与 `gles_pixels.py` 的同源计算。关注零色差、退化切线和相机切换。 | GLES 3.0 要测独立顶点与片段链接，不能拿 3.1 计算路径代替。MSL 文本、DXIL 编译和在设备上渲染是三种证据。 |
| 物理、动作与特效：`engine_physics_next/`、`zenith/physics/`、`vfx_engine_next/` | 从 `physics` 选择实际入口，固定时间步与随机种子，再对照标量与向量路径；用 `tools/zenith_physics_tests/` 下的接触、水域、时间线与回放检查。 | 看 `zenith_bridge.def` 与结构尺寸；同批输入分别看水域、刚体、布料及全房间，不能拿单核计时当整帧。 |
| 镜头与提示：`native_runtime_bridge/camera_director/` | 视锥、碰撞与构图分别查 `lens_query.hpp`、`whisker_spring_arm.hpp`、`dual_focus_framing.hpp`。改 HUD 再核对 `caption_msdf.hlsl`。 | 用相同轨迹重放角落退让、锁定切换、字幕重叠；避免开始绘制后再推进游戏状态。 |
| 声音：`zenith/audio/`、`tools/zenith_audio.py` | `audio` 先核对声道、采样率及块长；检查 `callback.cpp`、`spatial.hpp`、`lagrange.hpp` 的延迟和声像。 | 先测静音、脉冲、移动声源及多次回调；静态输出无削顶并不证明实机无卡音。 |
| 桌面、手柄与触控：`cross_platform_runtimes/`、`tools/zenith_pad_command.py` | `fold` 校验目录映射，不直接修改游戏目录；`pad` 比较按压、释放、切页。Android 查看 `TouchController.java` 和 `DuelPad.java`。 | 先查坐标变换和页面焦点，再看指针取消、断开后释放。主机回放不是四系统真机验收。 |
| 启动和管理：`kritika_test/tools/KritikaLauncher.cs`、`gm_app/KritikaGM.cs` | C# 5、.NET 4.0、x86 编译，逐项检查 PE 头、导入和桥导出；管理写测试只能指向新建的测试库。 | 查配置来源和工作目录；检查 `tools/zenith_install_tests/` 下的安装与回滚脚本时用隔离副本。用 `tools/find_zenith_cn_settlement.py` 清点授权资源候选，运行 `tools/test_find_zenith_cn_settlement.py`，不改玩家目录。 |

Windows 手柄练习入口：单独运行时，将 `KRITIKA_SDL2_DLL` 设为与 Python 位数一致的[官方 SDL2](https://github.com/libsdl-org/SDL/releases/tag/release-2.32.10) DLL 绝对路径；已随工具打包的 `tools/native/SDL2.dll` 可直接使用。Linux 保留系统 SDL2，不应让独立工具接管已在运行的游戏事件泵。在仓库根执行 `python tools/test_zenith_pad_sdl.py` 可用两个软件手柄验证按压、释放和拔出；该结果不是实体手柄、触屏或原游戏实测。

### 高级设置快捷键：区分“注册成功”和“窗口已经释放”

[InGameSettingsAccess](../kritika_test/tools/Launcher/InGameSettingsAccess.cs) 管的是目标进程前台窗口和接收热键的原生句柄，不是全桌面的键盘钩子。排查 `Ctrl+Shift+F10` 时先看焦点是否属于指定进程；失焦不应抢走别的窗口的快捷键。若用户明确关闭该功能，除了注销热键还必须销毁接收窗口；再次开启时按需创建。目标退出不应连带退出启动器。

Windows 上可以用自有 WinForms 窗口分别检查失焦、回焦、关闭设置和目标退出。检查句柄寿命要看系统 `IsWindow`，不能只看选项值；自有窗口组件实测也不等于原版实机进城。

### 两端同时改时

1. **先写对照表。** 一行一个真实输入，列明接口版本、字段宽度、单位、坐标系、无效值、更新时机。
2. **分开固定输入。** 服务端保留收到的业务值、结算前后和实际输出；客户端保留解码、呈现值及调用时刻。
3. **确认最早分歧。** 首个不同字段通常比最后的画面症状更有用。先查编解码与精度，再查数值或显示。
4. **做回退验证。** 用同一输入比较新旧开关、异常拒绝、重连及重放。只接受能从当前源码复现的记录。

## 从玩家的操作定位代码

例如，角色强化后攻击力没有变化。先对比“强化前、服务器提交后、重登后”的物品 UID、等级、装备位和面板值。
如果等级没变，先查第 6、7、10 行；如果等级已变但伤害没变，转第 4 行；如果只在重登后丢失，转第 1、6 行。
先写一个能复现差异的断言，再动对应的一层。这样可以避免一处错误被多层补丁掩盖。

下表的左列是**职责名称**，右列是**本版本的真实入口**。前缀省略服务端的
`server-source/src/main/java/org/jfzr/`，类名省略 `.java`。没有把逻辑分区说成全部物理迁移完毕。

| 领域（按需求编号） | 看哪里、如何改 | 最小验证与不能丢的行为 |
|---|---|---|
| 01 `gateway` | 用 `handler/GatewayHandler` 和 `handler/GameHandler.onPacket` 区分登录服与游戏服。新上行在 `buildRoutes` 选正确的会话、村庄或战斗前置条件，通过 `gateway/UnifiedOpcodeDispatcher` 绑定，不在入口重复消费。 | 先用 `ZenithDispatchRegression` 复查四种开关组合，再对照新建与重登快照；过期移交不得创建第二份角色。查表计时不等于完整响应。 |
| 02 `world.town` | 从 `game/TownTravelSync` 查落点，再沿 `net/aoi/VillagePositionStream`、`SpatialAoiGrid`、`TieredInterestGrid` 查观察者。先明确位置单位和有效村庄，再改兴趣半径。 | 运行 `PositionStreamTest`、`TieredGridTest`。同村两端实收，异村不得收到；跨边界、重登、离村逐个看列表。 |
| 03 `world.stage` | `handler/StageHandler` 管入口与生命周期；`world/stage/StageGraphReader` 读结构，`StageWaveRuntime` 推进，`StageWaveProtocol` 编解码，`StagePortals` 查门。先核对事件、扇区、目标，再处理条件。结算源缺失时先查 `data/StageSettlementMigration` 的启动拒绝，再用 `tools/zenith_settlement_source_audit.py` 查看只读证据。 | `tools/test_zenith_settlement_source_audit.py`、`StageWaveRegression`、`StageRoomIntegrationRegression`、`ZenithStageObserverCheck`；点亮过门、失败、掉线和二次进图。结构遍历成功不代表全部关卡可通。核对资源版本、重复规则与正常导入；不补空 XML、不跳过启动迁移。 |
| 04 `combat.engine` | 查 `combat/SkillCast` 的施法上下文、`HitFeedbackValidator` 的命中证据，再到 `DamageFormulaEngine`、`ZenithImpact`、`ToughnessEngine` 和 `game/PlayerStatusCalculator`。先约定时间与倍率单位，再改公式。 | `ZenithDamageLimits`、`P12CombatReportRegression`；对比白板与强化装备。核对实际扣血、耗蓝、拒绝分支和帧序，不把普通攻击当已归因技能。 |
| 05 `pvp.arena` | 从 `pvp/arena/DuelFrame` 追至 `DuelMotion`、`DuelTimeline`，结算前核对 `PracticeRating` 与 `PracticeSeason`；训练、匹配和赛季统计分别处理。 | `DuelReplay`、`RatingCheck`；比较按帧摘要，覆盖修正窗口两侧、重复帧和断开。离线回放不等于联网竞技。 |
| 06 `character.inventory` | `feature/InventoryActions` 分流，`data/dao/InventoryActionDao`、`InventoryDao` 与 `InventoryCapacityDao` 决定实例归属、槽位和容量，`protocol/InventoryBuilder` 生成视图。先检查同一物品是否只是换页。 | `ZenithIdentityRegression`；测满包、跨页、穿脱和重登。物品 UID 是实例标识，不等于模板 ID 或格号。失败不能留下空位、重复物品或多扣钱。 |
| 07 `economy.market` | 商店从 `game/TownShopSync` 下钻；回购与分解看 `economy/BuyBackService`、`DisassembleService`；回购恢复状态查 `data/dao/EquipmentDao`。双录由 `economy/zenith/UnifiedGameLedgerRepository` 处理，拍卖看 `AuctionEscrow`。用同一事务、同一 UID 和交易键核对转出与转入。 | `MerchantRepurchaseWireRegression` 对照预览、交付和重登后的耐久及有序状态。`ZenithLedgerRegression`、`ZenithLedgerProperties`、`ZenithShopNetworkProperties`；中途失败、重复确认、余额和 UID 对账。未走主账的路径不能靠补一行日志冒充已接入。 |
| 08 `social.community` | `social/community/FriendRequests` 解析请求，`CommunityIdentity` 判定对象，`FriendLedger` 维护关系；聊天另见 `economy/ChatSync`。先标清账号、角色、房间各自作用域。 | `ZenithSocialRegression`、`ZenithSocialLoopback`；依次检查双端好友状态、重发、拒绝与分属不同房间的消息隔离。 |
| 09 `progression` | 从 `world/quest/QuestXmlCorpus` 和 `QuestSdbRules` 读要求，`QuestNpcScope` 收窄目标，`data/dao/QuestRuntimeDao` 与 `QuestDao` 判进度，`game/QuestSync` 回放。变动前先找前置任务和奖励来源。 | `QuestNpcScopeRegression`、`QuestCompletionRegression`、`QuestGuideSessionRegression`；覆盖接取、错误 NPC、重登、领取两次。缺少触发语义不能推定任务已完成。 |
| 10 `balance.design` | `balance/SingleplayerBalanceProfile` 是配置入口；升级与掉落看 `SoloProgressionPolicy`、`SoloLootPolicy`，强化看 `balance/EnhanceService` 和 `economy/zenith/EnhancementPrd`。先改一处参数，再测关闭开关的原始结果。 | `BalanceVectors` 对照 Lua 与 Java；`server-source/tools/zenith_forge_loopback.py` 验证重登后的保底进度。报告逐次抽取和失败连长，不把仿真路径数写成网络样本数。 |
| 11 `fairplay.authority` | `fairplay/SessionObservations` 收集观测，`CombatConsistencyValidator`、`MovementConsistencyValidator`、`EconomyAndProtocolValidator` 判定各自不变量；`fairplay/telemetry/SequentialMonitor` 汇总。 | 只在隔离样本上运行 `FairPlayValidatorRegression`，保留正常延迟与乱序重放对照，不对真实账号施加操作。模拟零误差不等于线上零误判。 |
| 12 `admin.console` | 从 `admin/AdminControlPlane`、`AdminAuth` 看权限边界，`ConsoleData` 负责数据，`LiveGmOperator`、`SqliteWriteBatchEngine` 涉及受控写入。默认选择只读入口。 | `AdminControlPlaneRegression` 只用新建的隔离测试库；确认匿名拒绝、失败不落库、受控成功只有一次。不能拿真实玩家档验证管理功能。 |

### 操作如何到达玩家

```text
连接 → net/ConnectionHandler.dispatch
  ├─ 登录或选角 → handler/GatewayHandler
  └─ 游戏服 → handler/GameHandler.onPacket → GameBatch → 已冻结的路由表
      ├─ 内存状态：房间、施法、位置 → 约束核验 → 有效的观察者集合
      └─ 持久状态：检查角色和物品 → 同一事务改余额、实例与配对记录
         ├─ 完成提交 → 业务结果与客户端快照 → 客户端显示
         └─ 失败回滚 → 用相同身份重新读取，确认没有半次变更
```

这张图是排查顺序，不代表每条消息都要写库。先在相应处理器检查实际接入。
协议层负责字段顺序和消息边界，业务规则不应散落在编码函数中。新增处理器需要旧模式、成功、拒绝与重放四类对照。

### 看清 Win11 验收回执是否真正写完

用 `tools/WIN11_ONECLICK_VERIFY.ps1` 运行已配对的检出目录。`verification.json` 是进度文件：`run_state=running` 时，哪怕已有截图或个别步骤返回 0，也不是最终结果。结束后，先核对 `quick=false`、`run_state=complete` 与 `finished_utc`，再核对同目录 `environment.json` 中的两个提交与回执 `heads`、`final_heads` 全部一致。最后逐门读 `gates`：运行结束不等于验收全通过。

SBF4 的 `source_field_examples[].source_path` 由根名和逐层、从 1 开始的同级子节点序号构成，不包含原字段值。拒收原件按这个位置核对原始声明；不能把空值填成 0 或用二次读取同一错误值证明无损。

## 修改前后按这个顺序重跑

先准备两个干净的测试副本。以下是 Linux 或其他兼容 Bash 终端的示例。每个变量都要设为绝对路径。
`SERVER` 与 `CLIENT` 指两仓副本，`OUTPUT` 指两仓以外的新建空目录，`RESOURCE` 指只读资源副本的 Resource 层。
`SPEC` 为收到的完整总纲原件。用受信的本地工具链，不要从日志中复制陌生的可执行命令。

```bash
set -euo pipefail
: "${SERVER:?}" "${CLIENT:?}" "${OUTPUT:?}" "${RESOURCE:?}"
(cd "$SERVER/server-source" && python3 -B test.py --build-dir "$OUTPUT/build" \
  --resource-root "$RESOURCE" --require-probes)
(cd "$CLIENT" && python3 -B -m kritika_client_toolkit -h)
for side in server client; do
  project="$SERVER"
  if [ "$side" = client ]; then
    project="$CLIENT"
  fi
  (cd "$project" && git diff --check && python3 -B tools/test_readability_lint.py)
  python3 -B "$project/tools/readability_lint.py" --root "$project" \
    --output "$OUTPUT/$side-lint.json"
done
```

- 服务端用 JDK 21；先保证有只读参考包、依赖和完整的脚本目录。黄金探针对比同一输入的**两端返回与内容**。
  同样拒绝非法样本也可能一致；不要把每次子调用的返回码都当作 0。
- 每仓先看 8 个单测是否都实际执行，再核对 13 项指标及逐文件清单。若历史引用不可用，
  用 `--reference` 明确给出对应仓库独立、未经修改的基线副本，不能把当前目录作为自己的基准。
- 上表的回归类名用于在项目内定位用例。把相应场景加入回归，不要假设运行基础套件就执行了所有扩展入口。
- 手写脚本只用 Python 3.11 或更新兼容版本，需项目规定的语法分析依赖。所有生成物放到仓外；
  编译完成后用新进程跑正例、拒绝、回退、重连四类测试，保存原始命令、时间、输入摘要、输出和返回码。

### 冷编、复查与交付是三件事

```bash
CHECK="$SERVER/tools/VERIFY_ZENITH_DELIVERY.py"
python3 -B "$CHECK" index --spec "${SPEC:?}"
python3 -B "$CHECK" rehearse --server "$SERVER" --client "$CLIENT" --work "$OUTPUT/cold"
python3 -B "$CHECK" review --server "$SERVER" --client "$CLIENT" --work "$OUTPUT/cold"
```

第一次演练前 `cold` 不能存在。演练需要 Linux 的 C++ 与 i686 交叉编译器、
支持 .NET 4.0 的 C# 工具、Java、着色器工具，以及两仓匹配的本地只读依赖。
演练先把指定源文件装入仅用于自测的压缩包，分离只读外部输入，再从空目录解开、逐项构建。
复查会重新比对源文件、二进制、参数和日志。两步均成功只说明该组输入可构建，**不证明**玩家设备可用。
只有完整的正式证据目录存在时，才运行：

```bash
python3 -B "$CHECK" audit --server "$SERVER" --client "$CLIENT" --work "${EVIDENCE:?}"
```

查看首个失败的锁、对应的实测和证据缺口。不能用演练目录代替正式证据；没有独立判定器的要求必须保持未通过。
记录性能时保留所有轮次、样本总数、中位数、尾部和范围，并注明设备、后端与测试入口。
每次实际替换前须在独立副本上确认清单、安装、完整回滚、重复回滚和故障回滚。禁止写入真实存档或覆盖原始资源。

### Windows 一键核验：临时文件和回执分别存放

在 Windows PowerShell 运行 `tools\WIN11_ONECLICK_VERIFY.ps1`。默认把临时目录放在本次回执目录。
若要用当前用户的 TEMP 盘做编译和浏览器工作区，先在 `$env:TEMP` 下建立一个专用目录，
再传 `-ScratchRoot <该目录>`。只接受 TEMP 内、仓库和只读目录之外的现存目录。
每次运行只建一个新子目录；正常退出或 Python 异常展开时只清这个子目录，其他同级工作不动。
报告、截图和步骤日志仍在 `Workspace\p22-validation\verify-*`。
`environment.json` 分别记录这两条路径；`verification.json` 的 `run_state=complete` 不等于全门禁通过。

### 排障速查表

| 现象 | 先核对 | 下一步 |
|---|---|---|
| 同一操作响应两次 | 会话、路由、交易键、重试次数 | 对比第二次请求前后的余额、UID 与流水。只修最早重复执行的那层。 |
| 过门后怪物消失 | 关卡、扇区、触发条件、门目标 | 从同一角色重进，检查触发与创建记录；没有正向链接时不要猜。 |
| 出现乱码或断字 | 源编码、替换占位、字体轮廓及字宽 | 比较原字节、解析值、映射值和实际呈现，按首次分歧排查。 |
| 编译通过，启动失败 | 目标架构、依赖路径、PE 导入与运行平台 | 在目标环境复现，保留启动日志。静态兼容结果不能替代启动。 |
| 单项计时正常，整帧超时 | 输入规模、争用、内存和各层计时口径 | 先在无其他负载的独立进程重复相同场景；保留每个慢样本。 |
| 回执不一致 | 两仓摘要、参考版本、构建与样本标识 | 新建隔离目录，从最近未变更的输入重跑；不要改旧回执。 |

### 自有手柄练习：重开与断连

普通入口是 `python -m kritika_client_toolkit pad`。单次重开必须在同一个前台焦点周期内读完所有座位；中途失焦、重新获焦或第二席断开，都不会清掉现有回合并误发重开。断连会让两席释放输入，要求完整对局时则明确不给录像或分数。
`tools/test_zenith_pad_batch.py` 覆盖读第二席期间焦点切换与断开。SDL 自带的虚拟手柄、离线输入回放与真实 USB 手柄是三种不同证据；不能互换。

### 硬件档位与原生物理：先核输入，再核输出

- 桌面档位生成入口：`python tools/p9_profile_builder.py docs/ENGINE_CONFIG_CATALOG.json --client <独立测试目录>`。输入是 p6 模板与两套 GPU 登记 XML；两套表都通过验证才发布，逐文件原子替换。显卡别名里的分数是配置策略，不是帧率实测。重新运行应得到相同字节；坏掉的第二套表不得动已有档位。
- 源码和回归分别在 `tools/p9_profile_builder.py` 与 `tools/test_win22_profile_rates.py`。二者检验的是这 12 个桌面策略，不替代其他硬件档位或手机手势实测。
- 自有物理库从 `engine_physics_next/Makefile` 的 `all ultra` 构建；`ultra_room.hpp` 将基础态和带版本的状态依次写入同一快照。先比较连续帧的原始字节，再看耗时。JDK 21 的 `NativePhysicsBridge` 有独立的完整 120/1,000 步入口；`--fracture` 只验证断裂输出，不能代替它。

### SBF4 来源证据和不可泛化的数值修复

- `kritika_test/tools/sbf4_schema.py` 在独立原始 XML 解析后应用确切类型和数值规则，编译器与独立回读器使用相同的字段合同。单纯产生二进制不代表源资料通过验收：数值源审查有未消除问题时，正式 CLI 拒绝持久化。
- `sbf4_native_action_values.py` 是根据本机原始静态记录逐一复核出的有限、源码绑定的恢复表：105 个原始职业/怪物动作目录中 `RotationDown_Z_CW/PlayTime` 的空值及一个 BlackWidow `Counter_Attack/PlayTime` 非法尾部，必须匹配原有类和完整原始文件 SHA-256，才在瞬时解析树中恢复原生实证的 +0 或 0.05。不同文件、不同 owner、改动过的原始字节不继承这项证据。只要一个其他字段仍有未解决问题，整份来源仍被拒收。
- `tools/tests_p20/numeric_source_gate.py` 与原有 SBF4 CLI/回读合同检验普通空值、非法数字和相似 owner 不被误放行。证实新来源需要独立原始字段位置、明确声明的不同值对照、合法持久化回执及与显式正确值的二进制一致，不能猜写原始 XML。
- 自有练习房间 `tools/zenith_pad_projection.py` 的普通提示线框复用固定单位圆坐标并每个共享顶点只投影一次；所有原生可见性查询及输出顺序不变。`tools/test_zenith_duel_axes.py` 用实际自有原生相机验证线框与回滚，不等同于原版客户端、G19或G54。

### 精确 SBF4 来源与离线原生提示图形（CP223–CP226）

- `sbf4_native_action_values.py` 新增两类原生证明，保持原始 SHA256、确切类与动作/状态 ID 的三重绑定：DuelBoss_Yolana 具体覆盖下一动作概率原错误词元 0.a，实证为原生 +0；MiniGuardian_C 普通/Easy 及 BigHughTroll 指定状态 StartTime 的空值或 0,5，原始带计数的状态 ID、邻接浮点字段、生成时间文本与同类明确控制均证明原生 +0。仅这些原文件可在临时解析树纠正。别把 0.a、0,5 或空字段当成一般数字语法。定向经真实原 CLI 落盘、独立回读和显式正确值二进制等价，原有106份对应输出不变。
- `FrameData.draw` 轨迹连续矩形共用相邻像素区间，边缘及绘制先后不变。CP223 六种模式逐帧 RGB 完全一致，普通长时间保持/爆发轨迹绘制调用大幅减少；不代表实体手机或原版 HUD。
- `caption_atlas.hpp` 的一次冷图集生成按相同局部像素共用原生段距离，再按 glyph 既有有效分段取最大值。CP226 原生50,688 RGB 字节完全相同；16个独立MinGW进程冷第一次 cycles 中位16,231,990→5,953,316。完整已有 ultra DLL 编译及1000/1000校验通过。双房每次288帧既有字幕尖峰测量中候选25/2304、原21/2304，G19硬目标0/288尚未达到。本次atlas冷生成改善不是G19热字幕更新或G54 Edge稳态提升。
- CP225 曾尝试缓存 Edge 图表内部，仅四种740帧像素对照已出现不等，故未发布。真实20秒P95仍需原验收入口独立复测；不把短测/纯组件耗时合并推断成达标。

### 私有录像库的幂等登记与精确导出（CP228）

`p18_replay_library.py` 新建登记在事务内核对真实 SQLite 写入行的ID、时间、pinned、数据源、帧/轨道等元数据及载荷长度，随后按冻结的原KD2摘要流式写BLOB。重复匹配相同ID/摘要时还需核实已存载荷全字节与源一致；不可借重复登记改收藏与结束时刻。导出使用同一只读快照，长度也须与BLOB实际总长相同，不许仅复制一个合法原始前缀而忽略尾部损坏。现有`p18_replay_smoke.py`入口包含六种真实私有SQLite写入/存储异常、三种历史轮换异常、396,000个跨语言整数及12,960帧时钟对齐。均为自有Windows私有录像组件，不是原版团本、云档或物理装备的实机验收。

### 原始 SkillList 距离字段的原生证据边界（CP230）

七份原始职业 XML 共237个拼写有歧义的 distance float2，233个条目在真实只读原生 SkillList 中获得技能／职业、字段位置、角度布尔邻接和值均一致的证据。其中五份文件共157个条目具备完整证据，另有332个同职业明确型别原生对照。另两份仍有四个字段无充分独立对照，不按猜测重写。

只有五个原始整文件 SHA 精确匹配后才恢复该特定字段；五份原文件旧全部拒收、新全部持久化逐字节回读，五份独立显式合法值编译与新二进制一致，改动任何原始字节拒收；另两份仍严格拒收，既有五套前后测试10/10。未运行本检查点全量 W07，不从此推算已验收。

### 地图依赖只读扫描边界（CP231）

CP230同一4653份原始XML完整门禁前/消费/后三份表一致，4094真实落盘回读、6明文、553拒收，W07未通过。真实Edge20秒89样本P95 .250ms，G54仍失败。

地图依赖扫描仅一次有界读取并按同一已打开文件的大小和修改时间核对；正常源扫描不改原件。文件扫描期间实际被改写、索引后实际消失两类旧红新绿；既有环境/效果两套前后4/4，18个地图及512个FE126描述夹具生产入口语义逐项完全相同（测量字段除外）。结构字段和多层闭包扁平化，固定扫描本次深嵌套3→0。该测试是隔离Windows软件夹具，非原版游戏/实体手机。
另512份具有正规UTF-16LE计数NUL尾词的真实结构化夹具，每份12条旧通用链接、6条明确Polygon链接均非空且前后逐项一致。

### F_Lolita 原始距离字段的独立前缀证据（CP232）

原Ataraxia旧后置激活脚本不一致，不能沿旧证明硬套。独立核验294个旧已知结构中完整计数Action/Preceding前缀后恰有两个原始标志；291个明确类型控制。Ataraxia唯一52字节前缀结束后两个标志在414偏移独立定位float2，实际正零对，明确角度与启用标志一致，F_LOLITA_03同类11明确定义控制、相同行结构2、两种不同明确值。旧脚本差异绝不改。加既有41项可证明此原文件42项；三处MagicGunner的候选119字节间隔与后置锚点虽分别唯一，但同职业且完全同中间结构的明确类型对照仍缺，继续拒收。

完整原文件SHA固定，实际旧拒收新落盘独立回读42项；显式0同二进制、任何原字节变化拒收，旧五份二进制完全相同、五既有套件前后10/10，MagicGunner仍严格拒收。最新全量W07仍是CP230实测4094/6/553，CP232定向结果不冒充全量。

### 已证实的弹体速度值与不采用的HUD几何候选（CP233）

原 ItemBlusSpringProjectile、ItemSoulProjectile 的21、2个空白 float Speed 用独立原生固定计数字段结构定位，完整ID/类型/模型/形状/时间/TTL/动作值交叉匹配，各635、14明确原始速度字段对照；同结构至少两种值，23/23原生float32精确正零。原全量记录拒收原因只有这21、2个 implicit_empty_number。MagicGunner扩展原 Skill 全树搜索，25个同职业结构控制仍无完整同结构明确类型值，三个候选严格不通过。

两份投射文件完整原始SHA限定兼容实际旧拒收新落盘、独立回读23项；显式0二进制完全一致、改变原文件字节仍拒，既有五套前后10/10；原输入未修改。最新全量仍为CP230 4094/6/553，CP232与CP233定向结果不冒充新全量。

G54替代用原几何点构造单一SVG路径而非大量Path2D调用，四组实Edge各740帧、28,416,000B像素完全一致，但真实20s六次交错（每89–91样本）P95中位.240→.260ms，最坏.255→.295ms；未改善、不达.080硬门槛，保留原生产实现，不把本候选写入生产或测试。

### 原始 NPC 弹体间隔精确字段声明修复（CP234）

原 NpcProjectile2 的 ParliamentElite_Bc_Atk03 明文 ReHitInterval 类型 uint32，值0.14。原生固定结构独立定位293偏移，按明确的模型、形状、速度、持续时长、TTL和动作验证，float32字节295c0f3e精确表示原0.14。139条可完整核对的明确浮点间隔中，同动作组/类型/形状32条、七种真实不同值独立对照。仅完整原始SHA、该唯一owner和值限定，改声明不改值，原4,215,968B经实际原CLI旧拒收→新落盘1,724,334B并独立回读，明确float产生同二进制，改原字节拒收。沿用上检查点同一原生弹体模块与一次源SHA检查，之前两文件二进制一致，五既有SBF4套件前后10/10。Nidbark五处缺同组明确变化值，继续拒收。最新正式W07仍CP230 4094/6/553，本轮定向加一不能替代全量。

### 原生投射精确来源检查的非投射快路径（CP235）

G19精确同帧重复特殊年龄缓存已在CP181做过真实16进程原288帧全部几何逐字节一致的交错，P95 7.25→7.05µs但尖峰15→20，未达到原始选择门槛；本轮发现为同类已拒候选后不再重复测试，不写入生产，不能称0/288通过。

Nidbark扩展全原始Projectile树同组、类型、形状控制；五个原错误声明中0项有足够明确控制，原始输入无修改；完整源合法证据不足。本检查点没有新完整该文件CLI回读，仍不发布这个源特例。

实际生产恢复只可能发生在Projectile数组，先检查已解析原始树，无该根字段直接不做额外SHA；存在投射字段时仍做全部原文SHA与原owner条件。真实固定57个原始文件样本、完整归一化结果相同，额外SHA调用57→8、字节39954319→8105478；对49个已解析非Projectile原始树仅此恢复组件真实交错中位29.227→0.152ms，剔除两暖身，非整体SBF4时间或W07全量合格。三份已批准的原始文件实际旧新CLI持久化独立回读二进制完全相同，五个既有套件前后10/10，原输入不改变。

### 原始投射Scale证据边界与旧离线公式工具（CP236）

两份原始投射文件四处非法float3原始词法得到唯一不丢数值的候选分组，但独立计数原生固定Scale字段实际不同，Ryvius一个、MurcuRex三个；不能据原生值猜改原声明或将其当已通过，两文件保持原始严格拒收。

旧 verify-overlay-parity 已有CLI分离原分解表、显示卖价、原classic边界；同口径AST5→0（空catch2、长函数2、深度1），原两个反例现在核对具体失败原因。真实SQLite在PRAGMA被authorizer拒绝的明确隔离夹具，旧main捕获但真实连接仍开、改用closing后立即闭合，保留原rc1。真实静态仅五表明确字段投影源目标摘要一致，原始目录源哈希前后不变；原实际目录对照旧新一致（通过 {'disassembly_catalog_keys': 1332, 'disassembly_material_ranges': 1597, 'explicit_sell_prices_xml_checked': 20622, 'explicit_sell_prices_xml_unavailable': 0}），当前classic原CLI旧新结果同样（退出1）；正常与三拒收隔离夹具4/4，原两self-test入口同等结果。仅真实离线组件不伪称全部G24/CPI或完整W07。

### 旧classic单类真实精准复认证（CP237）

仅附加现有严格源哈希表一个通过真实当前JDK21 + 既有Lua完整纯函数域的 SoloEconomy SHA，26,712 Java行逐字节相同、其余五类、历史受认可SHA、数字阈值及原版源库存哈希全保留。正式原classic CLI 旧拒SoloEconomy，候选仍exit1拒EnhanceService；改动Solo源的一字节负向仍exit1拒，原两self-test完全相同。另一方面当前真实静态21,375行拆解正好42,750个报价与旧黄金摘要及当前原版/安装Lua一致，另72价格、1,700特殊费用一致；但当前原版Enhance、GetPrice、GetDisassembleFee原始SHA不同，且另有ZenithGrowth和ZenithImpact，保留严格拒收（不重新认证拆解、不覆盖原值）。不是G24或原版W10。

G19 新增一次私有原生诊断证据（无正式生产源码改动）；仅归因探索，绝不当作0/288硬门禁通过。

### 原StarEngraveInfo完全原生记录证实缺类型（CP238）

只对原始精确SHA且具名结构路径的14条记录、56级（42非空、14原生零默认末级）恢复42个遗漏的 RequiredGold int。原生SQLite固定结构逐字段从ID/计数开始，所有14条全记录完整解析、剩余原生槽全0，不靠搜索目标数字；另122级状态、210明示int小件金币、556明示耗材、420明示float概率、490状态字段完全一致，原映射按唯一键排序核对，未丢任何原数据。只补type，既有第一级/小件/数值和原件不变，变更原SHA仍拒。真实原文件532,290B旧CLI exit1未发布，现正式CLI exit0持久化及独立回读195,876B；用旧编译器对显式42个源声明的对照二进制逐字节相同，五份原SBF4测试旧新10/10。同口径源码/测试AST不增加，新工程源均≤450物理行。CP234其余549原拒收中本项闭环仅一份，待冻结全矩阵再计完整W07；W10明确未运行。

### 两份真实源仍缺足够独立原生身份（CP239）

CP238完整回执中BlueSpring升级与EnchantInfo_CN仍严格拒接空数值。对固定源SHA和现有原生只读静态表逐原始拥有者ID/hash独立核查：BlueSpring 503个Order空声明、原生仅6键，0匹配；EnchantInfo_CN 616个Price空声明、原生826键、仅1候选hash匹配，并不等同完整同版业务结构或明确价格证据。两份源和原生表原始字节前后相同，不猜数值或改原价、不将其写入编译规则，W07继续未达标。当前服务端强化事务修复不等于完整classical数值oracle，旧严格EnhanceService守卫及 G24全年CPI仍拒，不自动刷新任何其他SHA。

### 自有离线时间房输入保序与过期状态拒绘（CP240）

按真实本机所有者的派发顺序串行所有控制动作，不合并或丢弃；原并行fetch在按下延迟时松开可先到，旧所有者持续推进。实际失指针捕获事件释放、失焦/隐藏清输入，刷新使用本地控制版本拒绝过期状态。保持原0.93真实速度惯性，不改变联机/原版玩法、服务端同源约束或CSP。实际Edge159旧新同源真实本机Java三组旧红→新绿：释放实际顺序旧0→按下、新按下→0，300ms后Z每tick 0.09273→0.00117；真got/lost事件两边都有，新实际发送0，真实Z 0.10017→0.00158；旧迟到分叉0 DOM闪回、新不闪回且实际所有者分叉1不变。使用原真实600帧/10秒倒带/重播/238 IK入口候选再绿，3份实际截图，未验证原版人物移动或实体手机。该源AST1→0。

W07 主导Stage原负数声明固定原生头诊断：563原Stage行、261负值拥有者、其中256无对应原生唯一Hash；181原生键中经固定结构及同级区间核实的min/max各10正值控制，无一唯一原生位置，-1无确证同形原生记录；不以位图猜签名或补值。G19 新空栅格行跳过候选原真实C ABI及1536座位场景完全同，8旧/8新共16进程各288帧/34272 quads一致，真实尖峰17→19、P95 6.4→7.5µs，冷首帧20.5→17.7µs仍未达整体预设，不发布候选，G19 0/288仍未通过。W10明确未运行。

### 原生物理宽相建树（CP241）

已计算的最优分箱轴/切分对应完整排列暂存4,000B固定栈数组，选中后直接复用，移除递归建树中重复排序，不改评分、分区顺序或每帧路径，不增加此处堆分配。两侧Windows MinGW原make all和原check完整执行，327内部/328叶拓扑相同；实际旧新标量与16宽SIMD四份300步全状态1,603,608B逐字节相同、277,961接触、19,442着地，8个进程每组含64千盒及16其它边界构建，拓扑精确一致，直接千盒构建中位1.927900→1.534350ms（-20.41%），P95 8.558400→7.328400ms，过预设7%并采纳。原校验新增明确状态与树拓扑摘要。这里的kp_counter(3)未知默认0，绝不作为72帧/288子步堆分配证明；该门禁另沿原W02。不是原版W10。

### 自有道场已知HTTP结果与延迟/空应答正文（CP242）

原reply在正文为null或已收HTTP状态后等待正文超时，会丢失最终状态，永久400错误被按网络临时失败重复发送。现在响应状态只在HTTP非成功时记录，正文解析或原4秒预算到期都保留该状态，而成功头后无完整正文仍不算成功。普通错误消息及原408/429/5xx退避、一次性动作和排队顺序未改变。Windows真实Node回环HTTP旧新各四空正文/三个迟到正文、422完整错误及200成功，永久400空正文与超时旧错误重发→新不重发；408/429/503保持重试，200迟到超时仍待恢复，三迟读连接实际约4秒关闭。现有完整真实Windows Edge 159.0.4402.78 Java工坊浏览器入口回归含四个独立同源空正文故障、真实控制/时钟/画面/音频调度、无pageerror，截图与日志已存。非原游戏、外部网络或物理设备。

### 原生 G19 双轴独立精确除法候选（CP243）

在字幕格位选择考虑将两个独立标量double除法用精确SSE2双槽除法并截断，非近似倒数、原标量回退保留；原C ABI/原双房288帧/34272quads几何和96768行格位边界候选（含nextafter）旧、新、标量回退均相同。8旧8新未插桩进程（各侧2304帧且包含冷首帧），≥15µs尖峰17→18；真实P95 6.500→6.600µs、冷首帧中位21.400→21.050µs，预设判定拒绝且不发布候选，0/288硬门禁未通过。未改阈值或测试样本。

### 自有WinForms设置会话托盘释放（CP244）

设置热键对象的命名事件与托盘生命周期对齐，释放时只移出本人创建的菜单项、解绑本次事件、关闭计时器和接收窗，重复Dispose无副作用，保留实际前台限定以及下次启动设置。真实Windows .NET Framework csc两侧用原build-native-launcher.ps1各构建实际WinExe，再使用现有launcher_choices与自有WinForms窗口实际前台验证：旧托盘销毁后仍残留shortcut（IsDisposed=False、Items.Contains=True），新True/False，双方同一独立宿主菜单项目仍在、原下次启动偏好无文件写入，原有默认/开关/游戏XML隔离/AC温控/帧尾均绿。本定向自身窗口证据未验证真实Ctrl+Shift+F10按键或原版游戏内应用，W05/W10原版仍未运行。

### 原生确证MonsterBuff文字参数（CP245）

原MonsterBuff.xml 583个定义中两项红色Buff普通/Hard的等级1，6个具名BuffId/ChangeBuffId/CheckbuffId键各一次共12项被误标float。原始只读BuffList静态SQLite按既有独立完整记录解析5125项，对应两原ID、StateId、等级、float32 Duration、整个参数字典及每项确切文本全一致，另外28个同字段显式wstring原生同字典对照。仅对准确原始SHA和既定类型路径恢复12个wstring声明；不改原商业数据原字节或任何值，其它摘要/未知输入仍严格拒绝。原CLI旧拒新完整持久回读791980字节，与独立显式12类型旧CLI二进制逐字节相等，变更原SHA仍拒，5项既有SBF4定向回归旧新均绿，4文件固定AST零且生产各不超过450行。仅一个真实XML定向闭环，不将CP242正式矩阵4099/6/548改写，W07全量仍未达标。

### 原Projectile Scale仅缺闭括号的精确源合同（CP246）

对原10份Scale拒收文件逐一固定原始SHA、原唯一SDBM owner、原生固定float3前缀以及独立明确模型、类型、碰撞、速度、时限与动作，且同组形状的明确原生float3控制至少2个不同值。8份共10组原词法三分量全部保留，仅补最后一个闭括号，三float32原生位完全相同。另两文件包括逗号小数语义与原native向量冲突，继续拒收不猜；该前缀证据不称完整商业记录解码。原CLI八源全部旧拒；新实际独立持久回读8份共2896653字节，显式仅闭括号修复旧CLI逐字节相同，变更摘要仍拒，既有5项SBF4旧新全绿。仍拒其余0份（如有另字段），不把定向数值当作CP242正式矩阵或W07全量通过。

### CP246正式完整模式与CP247严格剩余源边界

CP246冻结实际同一4653源前/编译实际消费/后清单SHA全同，W07持久回读4108/明文6/拒539，同来源CP242净增9份；22/23退出0，仅compile-all-xml仍失败，总exit2。Windows真实自有Edge159稳态20秒P95 0.225ms，仍高于0.080ms；W05/W10原版未运行。不将定向组件或已拒收的原版数值当完整验收。 本次客户端为正式证据和真实边界更新，无未经验证的生产候选；正式原文件仍只读。

### 静态三角面细分精确顺序与字幕真实测量（CP248）

客户端实际MinGW双房G19另一候选：仅在上下两侧真实垂直距离均不可改善时提前停，保留原gap停止、遍历和边界结果。原生座位控制96768行逐字节相同；8旧/8新每进程288帧、34272 quads真实几何同一，尖峰18→19，P95 7.0→7.4µs、冷首帧22.3→24.65µs，不满足原候选选择及0/288，拒绝且不合入。

自有普通网格细分按三个原边是否选中映射8种固定三角输出顺序，不再逐边反复做三角查找；原有合法HalfEdgeMesh三角不变量、原方向/顶点ID、子面顺序和父编号不变。实际Windows既有NumPy/SciPy环境原closed sphere/sharp cube集成完整输出及所有数组digest旧新相同，8192个有效八mask控制和真实自建共享边51200面→64000面（6400选边）输出/来源SHA逐字节相同。4旧/4新每进程5次，组件中位249.542→146.917ms、P95 267.660→166.563ms，根据预定7%门槛与P95不增长选择生产候选。既有volume验证入口加入八case显式期望；仅本机CPU静态几何组件，非商业原3D运行、G19/G54或W10通过。

### 自有面部光照循环边界与网格缓存合法性（CP249）

极小负角度在浮点 modulo 舍入为整周期时，原相位取样越界；保留原插值系数并仅循环取样下标。Windows NumPy1.26.4/SciPy1.11.4，既有EDT 4测试旧过，新增直接终点回归旧红/新5全绿，16–32帧各3负极小值边界；真实自有24帧面部掩码及12162常规角度样本旧新精确SHA fd07db6c1570abd20d9eb5dd183d711e71a0b5c1450888c27019f2310fabf02e；3非法角度仍拒收。实际mesh cache 校验每组索引排序一次，保留退化/类型检查；8064个普通网格索引面完整排序/绕序/ACMR结果SHA 9b43f3d728bf759cd1605c60a654750f04eba9906609f2759a75a0d985f6fdb8，5非法索引仍拒绝。320000面同一数组的原新交错真实48/48样本中位17.209→10.954ms、P95 23.845→14.461ms，优化仅离线组件验证。非G19/G54、W10或商业原3D实测。CP246拒收源中 Stage 最多；此前原生Stage玩家限制结构诊断中256条负值无唯一native身份且相同样本没有可确认整数槽，保留拒收，不填空、不臆测原数值。

### 原XML单个重复注释开头与实际冲突拒收（CP250）

ReturneeInfo.xml原始UTF-16 28536字节、SHA d519d66947ce1ca19c3a9523f25ecf91cf205cec0ec7f6e74a927f87b5e755b2，编译旧因148行重复注释开头拒收；独立规范文档仅删额外一个UTF-16字符（2字节），171 XML节点及其余全部原字节原位保留。新生产仅原SHA且重复注释标识匹配时修复此注释分隔符，普通物理XML入口保持不修复。原文件实际编译、flush、重开独立字段回读6815B，SHA 56d8ac3cceeb6c563d11d0301842e13b96c6d0ff7e57a3ab20a926086f029a7e；旧与新对规范控制同一字节，追加空白的未知SHA仍拒且旧目标不变，5套既有SBF4回归两版本均绿。不是全W07或商业客户端实测，也无该原生静态表对应证明。相反Bg01Boss_Glassias、Bg01Named_GuardianGolem中原词法=-1与实际同名、同状态、原参数和EndTime一致的原生float32+文本StartTime=0冲突，分别117/97显式时间控制佐证解析，仍拒，不删负号、不将原值猜为0。

### CP250 冻结实机阶段回执（CP251 仅记录）

原生产Windows入口完整模式 quick=false，源双SHA 28544ba6ddd935e9e6184b39194819855d66b77d / 246a1becf3ed95c0bf58a38cf83631c0c15700ba，一共23步22退出0；唯一W07 compile-all-xml exit1、总exit2。原4,653 XML /2,186,356,632B 前置/实际消耗/后置逐文件SHA完全一致（整树0cc351f7063a981f3c5ea4429706e52e048e8d4392651cfaeec2e038aacf9a1c）。W07 4109持久回读/6明文/538严格拒收，ReturneeInfo 6815B完全同定向证据。G54真实Edge稳态0.255ms、短0.380ms，仍大于0.080ms，W09失败。W02 passed，W01/03/04/06/08 partial，W07/09 failed，W05/W10 not_run。服务端全仓固定AST 646+历史缺失1、933生产Java无超450物理行；客户端325，不能声称清零。四件实际交付均在CP250本机持久验SHA；本检查点同步真实冻结事实；新增普通定向变更另有独立回归，不是新完整矩阵，不补写真机通过。原版JFZR/Playable/原只读资源、main始终未触碰。

市场订单原排序比较和价格不变，只原地排序、每日材料整数求和复用，以及已解析整数CSV规范格式核验/汇总避免冗余元组；实际Windows现有365/730日线和17,520合成角色日、价格沿用负例原新两套逐项通过。未做真实静态365/730 CPI新鲜验证，不声称G24或性能硬门槛达标。

### 历史真实静态报价账本精确复跑与无原生身份拒收（CP252）

CP77历史已验静态报价JSON SHA 0c1d3877b395a57a808a1f47a7f90b66f1e731288ece2b890a2ca00eb117a792，当前不重新打开或复制含非零角色相关计数的历史DB，只读取已留存的静态报价投影。CP250旧/CP251新真实Windows统一CLI，24/500人×365/730日八份实际持久账本32张CSV和八完整报告原新各逐字节一致，所有CSV也分别与CP77黄金一致。730名义24人CPI 96.618–109.903，500人 96.627–108.748；500人成交活跃商品只占基期0.2723%，中价成交729/730日，高价0/730，116日钱包不足最低卖价、614日无卖方，最低卖价1068850/最高出价882088，0日有合格可付钱包。不能用部分成交和沿用价冒报完整G24，不调整原价钱包或交易公式，不声称新认证商业原公式。

本轮另核对Item/EquipmentSetAvatarInfo_CN.xml源33个ID/8条错误标注VisualEffectPath为int，原生EquipmentSetInfoList仅19记录、19个计数宽ID及hash结构真实控制全匹配，原33个源身份全部没有同ID对应。没有复刻或猜改类型，保留严格拒收、W07不签收。原件前后SHA相同。

### 自有三角网格余切算子的有限值边界（CP253）

旧路径仅检查输入顶点有限；极大但有限的真实坐标在叉积和范数算术中仍可产生 NaN/Inf，原两条新增回归真实失败（其中一条矩阵、度与质量皆NaN，另一条错误地接受超出可表示的三角面积）。在运算产生不可表示的范围/面积/累积量时明确拒绝，不输出无效稀疏邻接，不降低退化判据。既有三个自有网格解析回归旧、新均绿，新回归旧红新版四项全绿；NumPy 1.26.4/SciPy 1.11.4 真运行36种非规则球/三角组的CSR数据/索引/行指针、质量、度与固定点光顺数组逐字节同 SHA fad070e890d4f600426a3a53c39144202cf8071c487f1ffa06f111ade4a2be16；不是原版画质/真机W10或G19通过。

### BattlePassInfo_CN 同源及原生完整计数映射证实键类型（CP254）

原文件 SHA d250561856b459002d17a462a5eb6209fb265ec0f8bac29c86b157ff12c71606，RewardTable 60个空type键与同文件Rewards 60个唯一明确IdType引用一一对应。机器原生 BattlePassInfo.b SHA 5ada3de01ad6615623e0e0d3384e06f966ceb9b77f54051e031ae39abc0c1f70，末尾从3386字节完整107条计数UTF-16键及值/数量直至13004B EOF，60个原键全部有唯一对应。两区域原值不同（60条奖励与原生都不相同），严禁迁移原生道具、数量或配置；只在确切源 SHA 补上60个IdType。5套既有SBF4测试旧新均绿；实际原源旧拒新21604B持久独立读回 SHA bfbc571256648de47f27df5c27771c63bce50a41dd2efd72b2cfd6337a284620，与显式只添60个类型的前后两侧二进制逐字节相同；同样含空类型但变化两字节的源照旧拒绝且原目标不变。原文件前后SHA不动，完整W07依旧未通过，等待本阶段全量源树复验。

### 固定NPC可见条件只恢复已证实类型（CP255）

原文件 SHA 1e5fae55d892e1f305cebec423df1f5ffdd5c9850b29a4e2033fc246053ac62d，59所有者/196条记录都明确写true或false；ConditionElements把作者明确的array误写在value属性。原生 FixedNpcShowConditionInfo.b SHA ac08a44f521eb8c5cfeba06d32dbc2beae074b8160bb86e2ef668db8597f18ee，完整46个所有者163条从头解码到11393B EOF，每条确证单字节布尔与计数UTF16条件对；45个同名所有者、38全记录精确，153/196同身份记录逐字段一致，43条区域差异和14个缺原生所有者仍保留原始作者字面量及完整条件，不猜任何可见性或任务值。仅固定源SHA恢复196个bool类型和196个明确array token，注释原样。原源实际旧拒→新51468B 独立持久读回 SHA ae58e36cdee14a02e80d748019c83b550cdf88a73254f6223431dda0c3e3c92d，与显式只恢复属性的规范文档旧新编译完全同；源变更2B仍严格拒且旧输出不改，5套既有回归旧新10/10。CP254正式4110/6/537，CP255定向合法新文件是否+1须后续正式全量，不能提前报整体通过。

### 原版结构证据不足的七份XML继续严格拒收（CP256）

JumpingCharacterInfo.xml 原10个RestrictedMainQuestId漏type记录均为同一明确源字面量，原生二进制出现12个同名计数字符串，但10个同身份类与PossibleClassTypes完整计数前缀无一对应，不将相同字面量假作字段类型证据。DailyTodoInfo.xml / DailyTodoInfo_CN.xml 分别14/7个明写的ture，实际本机同名原生DailyTodoInfo.db表零记录，不凭拼写猜布尔值。Skill/SkillPopupTemplate.xml原1084叶（31个SkillViewId、1053个item）均无类型；原生资源同路径存在.xml却实际解析报第405行第47列非法字符，未证明本工程有直接明文XML读取者，源DBList无明确路径引用。不增加明文排除规则。另Quest.xml/Quest_CN.xml各2处BackAttackCount漏type的同身份原生所有者全部缺失；TitleConditionInfo_CN.xml 51处GotHitCount漏type有48个精确原生身份、其中42处仅原始字节拼接唯一命中，仍不能证明该独立字段在完整类结构的布局，保留严格拒收。不降低W07、不猜数值或类型，原件SHA前后相同。上一次正式CP254 4110/6/537，CP255另有一份51468B定向已证；CP256没有新全量结论。C盘原储备不足按实保留，未运行W10。

### TitleCondition 计数原生结构进一步证实，整文件仍未验（CP257文档检查点）

CP256只找到原始字节模式，CP257只读按既有自有Quest stage原生读取器和同位置相邻计数目标数组进一步定位，51 GotHitCount / 8 BackAttackCount共53阶段，50同身份原生所有者、46有精确计数字符串阶段、44可按该计数布局读回。40+7记录分别证明同所有者/阶段、前置原生map数量1、目标类型/UTF16 key/独立4字节原始数值；严格原Quest默认值解析仅3例完整重合，其余存在区域原值、非默认标量或缺项，不能将这些原生数值导入覆盖原作。自有QuestSdbReader本已使用32位有符号数表示同构目标计数；这些明确源非负整数兼容该自有表示，不假定仅正数原生字节可独立证明上游有符号性。59项限定原文件SHA的私有类型元数据候选仅完成纯内存树验证：逐节点除精确新增59次type外，原属性、文本、所有字面值、顺序保持不变，改变源SHA不做恢复。仍未在实际CLI生成及独立持久读回、未跑全部五套既有回归，因原储备不足不选入生产，不将该文件计入通过。原正式CP254 4110/6/537与CP255定向另1文件不混计。W10未运行，原件SHA前后不变。

EnhanceInfo.xml 21旧RuneInfos与Item/EnhanceTableInfo.xml 23所有者408 RuneInfos，后者186条有EnhancePointIncrementOnFail等多种附加明确字段。本机原生EnhanceTableInfoList.db只有8个静态owner，零源同身份精确记录，没有完整计数数组或同身份三字段原始模式对照；不靠字面向量、概率形状或不同类显式type猜RuneInfos缺省类型，两个原源继续拒收。

### 低空间可继续完成的真实自有公式与经济账本改造（CP258）

公式有限解析器把条件句组单独提取，保留原语句、作用域和错误语义，必要中文维护头与深度违规固定扫描2→0。正常现有verify-overlay-parity.py --self-test旧新完整相同输出SHA e5eb5516f8bc748b6250ccb0b3a16dbefefd3a4c744f99ba5307635227c8ec9c，真实合成22,022售价格、7,084强化费、416强化概率样本；5合法条件分支和4语法拒绝旧新逐字节同。未读任何游戏帐号或数据库、未启JVM或大scratch。

纯合成经济账本以明示期初参与人数限制可实际撮合常规计数：单品每人至多一侧一件，登记24人一品至多12，两活跃品类上限24。此前人造账同时修改逐品与日总额便可通过其他一致核验；真实常规view函数入口365/730×单品/合计4旧错误接受、新全部拒绝，12/24合法边界及未登记旧库明确未知保留，既有全套旧新输出SHA d7203ede2ed09741a7233f3521e85b5c2e3f212edd593efa32904416d64e8cf8相同；新增集成用例随正式原入口全部绿，已清空专用合成临时目录。未改模拟或原价、掉落、公式、CPI，无G24实体判定。

另17份Village共39处WarpGate Radius原明写float3却只有标量；原生StageList 181记录中10处稳定Id/StageType/起始sector吻合，25条gate ID+Position+Direction唯一完整字节前缀，随后原生相邻词中0条原标量匹配；不能负责任地选择缺两分量或改为标量，继续严格拒收。Title 59处元数据候选原样保留但未做实际SBF4 CLI、独立读回及原5套回归，C储备不符不得选入。最新正式仍为CP254 4110/6/537且W09 .225ms失败，CP255另1定向文件不混入，W10明确未运行。

### 三项低空间仍可实证的自有静态经济/NPC证据修复（CP259）

订单簿原核验只看crossed和成交数，旧可在真实零成交时报错因、超登记买卖人数、虚假买价或钱包边界而发布。新只在证据边界检查同一已登记24/500参与者、ask/bid数量与存在性、可买钱包上下界及既有match_outcome；8个365日正式原command_run注入旧全错误发布、新全拒且无残留目标。最终联合回归再跑8用例，24人365/730正常实际发布四CSV及报告旧新逐字节同、前缀同，7历史不一致与短期限用例绿。未更改订单生成、价格、原公式或市场参数。已验历史CP77静态报价JSON SHA 0c1d3877b395a57a808a1f47a7f90b66f1e731288ece2b890a2ca00eb117a792（绝不重开历史含玩家数据的库）：24/500×365/730完整每角色CSV流哈希、日表、价格、簿及报告旧新同，不为500人多写大CSV。500人730日高价品仍零成交，每日真实成交子篮仅一品、首日值份额0.2722676%，G24仍非通过。

原静态来源报告以SQLite局部CAST误把7junk、3.5及1e-1等非法整金币当正值。现完整判定正整数，合法等价整值/指数保留，不猜空值或修改任何原值。真实自建内存表旧红新绿；原5登记Shop+2Item+1Crest的原SHA样本共Gold2956、Stack507、SellPrice632、RequiredGold310均明写int，原新实计1478/507/455/310一致；仅源值样本，不是完整SQL原库覆盖。独立D零玩家静态启动样本的经济目标表为零记录，不以该空样本假作真实全量经济通过。

NPC静态意向原immutable读取遇已有非空WAL可漏掉已经提交的新NPC。正式注册的自有npc-static-intents测试旧快照确实仅1行，新拒绝非空WAL，真实checkpoint关闭后读2行；未声称能原子发现所有活跃写者。原已有教学fixture旧新archive SHA23b401d51a3403c94ba2b1457217c20a3e1335332675705fba58c1028257b316、SQLite SHA521e48b8045635c9fad01957cb67047d01ec78ac609c6b3c369b7d26d91859ce完全同。只用独立原创合成、没有原版客户端/实战AI或玩家记录。Title元数据候选仍未实际CLI及持久读回，不计入W07。正式最近CP254 4110/6/537、P95 .225ms仍失败，W10明确未运行。

### 自有移动预算与原子存档回归（CP260）

便携JS原忽略公开宿主已登记RAM/空闲内存及大小写热状态/API，与同一16份XML的Python策略分叉。新沿原表目标内存、主机比例、余量及既有8KiB比例与热级削减计算，不修改任一档位目标；合法大小写API、热状态同源，非法超过原数值范围的报告为未知。Node22实测原2MiB RAM/1MiB free/critical/120Hz旧红，按原式新16KiB、30Hz、对应API；105组真实XML/Python计算对照逐项完全一致，原6种左右手、边缘取消和模板布局回归输出旧新同。它只是控制策略和合成事实，不是实体手机缓存实际占用、GPU或热状态实测。

私有存档事务原提交在异常处理之外，实际SQLite延期外键失败会留下打开事务。新同一事务路径处理提交异常并回滚，不屏蔽触发器/外键或当前投影摘要。普通pack及restore两个实际延迟提交错误旧红新绿；安全时间点保留、正常重试读回、其他合成角色未改。BLAKE3 1.0.8官方固定轮与Zstd0.26原标准向量，已有4写故障、初始化、34→30留存输出旧新逐字节同。普通注册snapshot/restore入口原先prepare时才校验相同游戏库与vault路径，旧两个未存在同路径实际先创建文件才拒绝；新先拒绝且未创建，已有同路径合成原库SHA不变，正常独立库snapshot+verify真实通过。最终联合提交故障用例双绿，既有自造600物品+原4张自有DDL的真实Windows未提交子进程退出41、旧新钱包/仓库回滚、其他角色与共享仓不动、逆向恢复、缺物品还原、integrity_check ok、修改后内容SHA 82487a16b0a4f21144292b00662e6dfa61dead67543b684b1aebad2c008b7d8b完全同，压缩载荷也相同；无真实玩家库读取、外发或云上传。

C原储备不足，未选入Title元数据，不将这些回归冒充W07/W09或实体手机/原版游戏验收。最新正式CP254 4110/6/537，P95 .225ms，W10明确未运行。

### CHD独立验证与原子索引发布，W07结构复核（CP261）

自有CHD直接build原先目标已写出才独立Index.prove，旧真实注入验证失败留下一个目标；新同卷专属暂存完全写出并独立验证后以独占链接发布，失败不留下输出、既有目标不覆盖。真实普通Windows原测试9成功/1 Linux LZ4跳过，新增失败与既有目标控制全绿；211原创合成键实际索引旧新均6944B SHA10f490f4441a2983cf537b33e4e26fe7d1c9f0483022b381f55a2edbdddc48dd。不读商业归档或原玩法，不声称LZ4真实原生。

BuildingEvent原6个SuccessRate误写int，原生1522B最大塔6、跌落7、六层结构的6个独立float32原字面精确，奖励道具地域不同完全保持作者值，后续同层条数、失败奖励计数、背景和四路径对照，原生末尾一个未知零词不猜。原候选五套既有回归旧新10/10；真正Title规范文档仍因24个隐式空数值被正常拒绝，原候选不能单独完成其读回；Building独立实际磁盘证明尚待，两个候选都不选入。 C已恢复，原只读总目录与W10规则保持，计划正式全量跑真实读回与截图。

### 暂存CP262、CP261正常完整矩阵实证收尾

CP261冻结双HEAD未改，正式控制器与CP254完全相同，C/D实际预检原储备不降；原4653 XML/2186356632B逐份SHA表 0cc351f7063a981f3c5ea4429706e52e048e8d4392651cfaeec2e038aacf9a1c 和CP254字节同。CP262签收时CP261控制器状态running、当前记录10项/9个真实exit0；仅此时刻快照，不把进行中项或独立组件当完整通过。W10仍原进程未运行。

CP262 BuildingEvent六层SuccessRate候选已独立从仍存在24隐式空数字拒绝的Title中切开，仅在精确原SHA恢复六个float32字段，不改变原数值或地域奖励。正常持久独立读回及既有5套原/候选回归已按队列待正式矩阵/固定AST结束，不提前合入；此前Title仍不通过：24个剩余空uint32均为RgEx_Arena Chains key=0，原24个唯一Title_NewArena3_Clear_5至120身份于现有同目录原生文件UTF16字面和长度计数字面均无记录；没有同身份原值证据，维持空值拒绝，不猜零或补值。保持原输入与未运行W10。

### CP261冻结完整实证与CP263定向生产交付

CP261实际控制器22步21 exit0、总exit2，原4653 XML/2186356632B前/消费/后逐份完全同 SHA 0cc351f7063a981f3c5ea4429706e52e048e8d4392651cfaeec2e038aacf9a1c；W07 4111持久回读/6明文/536拒收，G54真实Edge20s 89样本P95 0.200000018ms仍高于0.080。固定AST服务端641+1历史、客户端334，934生产Java无>450物理行；本CP新定向扫描不冒称完整数字。W09正式少1步因C旧包装器后的固定公共TRC缺失，原回执如实保留；同一冻结JDK/native、原TRC SHA fb2757ff…独立正常Edge补测exit0，实际600帧倒带分叉幽灵与238帧IK 0.00cm，截图464a9915…；不能和正式步数合并。W10依用户要求未启动，main/原目录/独立未发布提交均不动。

BuildingEvent原6层SuccessRate声明误作int，原生有限六个精确f32字段证据、原版地域奖励值完全保留。实际精确SHA原源旧拒→新3346B独立持久读回 SHA407c5a1dcdbdc8d7ed194811cca8fa2788d89a4e6ecdae892c88f3915d560a54，显式仅改type原新二进制逐字节同，两个字节改变的源仍拒且原目标不改。五套既有SBF4旧新10/10。尚不计入旧CP261全量。另固定AST新增格式债已修清11项（涉及3个既有测试文件；Python AST完全等价，真实Windows Node105策略/静态NPC以及已回收同版本指纹依赖所能执行的保存见证旧新输出字节等同）。Title剩余24个同身份原生记录缺失不猜。

### CP264 定向实机：启动、普通状态落盘与原生声学

仍不是最终验收。CP261 冻结全量22步21 exit0、W07 4111持久回读/6明文/536拒收、G54真实Edge20s P95 0.200000018ms；CP263 BuildingEvent +1仅单文件实证未入正式矩阵。CP264 八次 CP260/CP263 实机正常 start/stop、本机三端口 TCP、587 stage/2067任务，同一新独立零玩家静态库最终逐字节恢复 SHA d2f3eea14e42d6b71662410a347c5c0cd94612d0779eaccee8651c71f7dc5830；去掉头两次暖机后旧 4.036/3.958/4.276 秒、现 3.828/3.760/4.646 秒。旧有测量帮助文件不可用，本轮保守 CPU 门槛仅旧0/新1样本符合，不能声称同口径性能改善，全部当前实际样本皆不满足 <2.5s。不变更启动条件、原始目录、main 或未授权独立本机提交；W10 根据用户明示未运行。

对13份原源CameraMoveInfo的异常float元组，同一原源身份/动作与现存静态记录成功对齐，但每份同一相机资源路径各出现两次，未证明字段宽度与作者值语义；仍严格拒收，不丢元组，不猜类型。

自有混音器停流声部压缩循环改卫语句，保持声部顺序与席位同步；本机原生MinGW PE64 16导出完全一致，既有WAV命令往返合成校准和八个独立声学场景+拒绝编辑尾流旧新实际结果逐字节一致；两席偏移打击及反射合成脉冲各215040帧的真实PCM及每块剩余声部数旧新精确同，覆盖中途空槽搬移。所改文件固定AST深度1→0。不播放实际音乐、不接游戏或声卡、不算实机游戏验收。

### CP264真实完整矩阵与CP265普通装备回执

CP264冻结原入口quick=false，23步22 exit0、总exit2；4653原源/消费/后逐文件2,186,356,632B与总SHA 0cc351f7063a981f3c5ea4429706e52e048e8d4392651cfaeec2e038aacf9a1c 一致。W07正式4112持久独立读回/6明文/535拒收。G54实际Edge159.0.4402.78 20秒89样本 P95 0.275000006ms（短0.370），超过0.080。W09同一正式矩阵公共TRC核对完成，600帧保存、10秒倒带分叉幽灵、238帧IK骨盆0.00cm真实回执，墙钟错槽10按实保存；W09整体仍失败，W10原JFZR按授权不运行。原始只读资源和main及独立未发布本机提交保持不动。
固定CP264扫描服务端639+1历史缺件，客户端322；生产Java934个>450 0。

自有SBF4索引单独模块仍保留原序、偏移、镜像及独立回读。本CP提交时定向完整真实验收尚未写完（或已执行失败），只保全精确候选，不把未完成试验添加到分支，不修改原验收数字。

### CP266 自有工程阶段核对：拒绝不足速的候选并简化手柄重启

最近正式完整模式仍为CP264：23步22 exit0（总exit2），W07 4112持久读回/6明文/535拒收、G54真Edge P95 0.275ms超0.080，W09仍失败、W10原JFZR按授权不运行。CP266是普通自有组件和性能定位回执，不是正式新全矩阵；原始源、main、独立未发布本机提交都不动。

自有手柄练习逐帧重启边界独立命名流程，原焦点、失联、中性帧及普通重启事件保序；真实Windows旧新各49项既有回归全绿（20+14+3+12），固定定向AST深度1→0，其余0。只是自有纯Python组件，不宣称实体手柄、原SDL或原版游戏输入。
G19真实原生诊断段探针576密集帧只定位，几何/字幕顶点同值。两邻格精确选择候选实际16原生进程旧新各8、完整原回归及1536普通合成控制一致；总尖峰20→19仅5%、帧中位4.0→4.2µs，未过原选择阈值，候选未入生产；0/288硬指标仍失败。CP265提交后完成SBF4字段索引真实8份原XML持久独立回读，所有输出固定SHA与此前正式结果一致，原有10组旧新测试全绿；组件墙钟改善2.49%、CPU反而恶化4.35%未过双7%，保留未选源码，不修改全量W07结果。

### CP267 普通实做：关卡许可落盘与批量编译覆盖路径

最近正式全量仍为CP264 23步22 exit0、总exit2；4,653原XML前/消费/后SHA一致，W07 4112持久读回/6明文/535拒收。G54正式0.275ms高于0.080；W09失败、W10原JFZR按授权不运行。以下均本CP真实定向工程，不替代全量、实体手机或原版客户端；原件、main和独立本机提交保持不动。

自有热覆盖批处理在启动工作进程之前逐一确定所选输出属于声明目录；原已有目录重定向会让普通批处理改写独立夹具，新入口正确拒绝、夹具原值不变，正常输出路径重试成功。Windows新合成夹具实际旧红新绿，原有SBF4五套回归旧新均真实通过。未触碰任何原XML或其它用户文件，原严格数值/类型与全量原子发布规则保持，不能计作新W07。G19密集字幕合并独立约束/格位循环的实测16进程几何精确、已有原生回归及1536格位控制相同；尖峰20→20、P95 6.75→7.70µs、帧中位4.45→5.40，拒绝不选，0/288硬门禁仍失败。
G54显示值缓存实际同样文本44组、既有旧新回归全绿，真实未插桩Edge六次20秒交错P95中位0.235→0.200ms，最坏0.240→0.260ms；未达到预设选择标准、不选入，候选全过硬门否。

### CP268 普通生产批量与原完整门禁

CP267冻结原入口quick=false，23步22 exit0、总exit2；4653原输入/2186356632B前/消费/后逐份SHA 0cc351f7063a981f3c5ea4429706e52e048e8d4392651cfaeec2e038aacf9a1c 一致，W07 4112持久读回/6明文/535拒收。W09状态failed；实际G54与其它详细证据属同一正式回执，W10用户明确原JFZR不运行。
固定CP267全扫描服务端638+1历史缺件、客户端321，生产Java934个>450 0；本轮定向扫描另计。
原main、只读原件和独立未发布本机提交不动；普通自有合成或组件实际不代替原版、实体手机或真实18系统多连接。
普通练习手柄按键分支、SDL适配事件循环、摄影机/显示资源寿命三个原生产文件平坦等价，Windows真实Python旧新各62项既有/新增纯组件回归均过；固定定向AST3→0，原队列上限、失联、双座输入顺序、正常和异常退出逆序关闭不变；未使用实际SDL DLL、物理机、OS输入或原版游戏。
