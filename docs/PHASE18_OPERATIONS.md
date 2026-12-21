# Phase 18 双仓运维入口（当前可用范围）

从客户端仓库使用 `python tools/kritika_ctl.py --help`。截至第 28 份检查点，入口有 15 个固定子命令，不提供执行任意历史脚本、修改启动保护、覆盖真实存档或绕开客户端正常加载方式的快捷操作。

|命令|实际行为与边界|
|---|---|
|build-turbo|传 `--server-root <服务端仓库> --stock-runtime <机主明文运行快照> --output <新目录>`。沿用已审核的配套清单读取器；只选核真的八张原表，保存原字节并建立可按来源、标签和值查询的 SQLite 树。当前不是整款游戏或所有地图的 Turbo 加速包。|
|bake-shaders|传 `--output <新目录>`，可传 `--dxc --spirv-val --spirv-cross` 三个工具可执行路径。五个既有 HLSL 入口顺序输出十五份 DXIL/SPIR-V/MSL；通过 Vulkan 1.1 验证器，无 Apple SDK 时不声称已生成 metallib。|
|install|传 `--game-root --package --manifest-sha256` 预览，加 `--backup-root --apply` 才执行。只接受上面两类纯数据包中本版列明的文件，只落入独立的 `kritika_test/p18_assets`，不替换原引擎或改原配置。该步骤不是完整 Phase 18 客户端安装，也没有声称原进程加载了这些新资源。|
|rollback|冷备凭据决定恢复范围，实际还原前校验现存文件；后来的人工编辑会阻止覆盖。|
|switch-lang|核验独立 ZIP、使用正常的原生语言文件和 PatchConfig 语言字段，见 `PHASE18_LANGUAGE_DELIVERY.md`。|
|tune-hardware|只读探测并推荐真实存在的现有 XML。修复历史脚本默认把未测 GPU 报成 2 GB、把 Linux 内存固定报成 8 GB 的问题；显存未知时明确标为未测，手动输入单独标识。推荐帧率绝不是实测帧率。|
|lint-all|传 `--server-root <服务端仓库> --output <新目录>`，用具备 Tree-sitter 依赖的 Python，并将 PowerShell 放在 PATH。串行调用双仓同一语法门禁，有红项非零退出。Git 基线按扩展名选源码再读 blob，不归档整仓资源；稀疏签出但受跟踪的源文件从索引取回，不能静默漏检。|
|verify-all|阶段三传 `--server-root --evidence --output`。实际运行双仓 AST，并核对同一轮 60 门禁和 75 玩家场景的记录与原始证据。缺失、受阻、失败、错提交、模拟代替指定实体硬件、摘要不符各自保留。现在的 `--plan` 只列 135 个编号，不启动集中终验，也不是 S51 或全部门禁已过。|

## 本轮可复核的读数
- 散列一致的 8 张原表共 **3,006 个结构性 item（包括嵌套元素）、10,557 个 XML 节点**；SQLite 完整性检查通过。形成九文件资源包（八个原字节 XML 和一份索引），本机清单 SHA-256 `65ab89fbe64f8bee44d2db73c3b6e71a72495a0b220b25625e33a49ed5409d78`。全部是本机私有构建，仓库不含原表。
- 微软 DXC 1.10.2611.19 编译同一仓库现有的 CelMain、FilmMain、ShadowMain、TensorMain、SpatialMain；每个有 DXIL、由 spirv-val 核对的 SPIR-V、由 SPIRV-Cross 输出的 MSL 源码。15 个文件的清单 SHA-256 `695ef1773e7b1d3841c29bcf79a8983254279d41d25dd29ccdb5323d169b69aa`。
- 两类包均走真实 CLI 写进同一测试游戏目录的隔离副本，再走真实 CLI 恢复，分别核对 **15/15** 与 **9/9** 个文件。未运行、安装或替换私有原引擎。
- 云机调优器实际读到 9 个可用逻辑 CPU、9967 MiB 内存；GPU/VRAM 未测。给出保守配置建议，不虚构独显。旧配置格式和参数均保留。
- 两个固定 Phase 14 基线，按任一路径含 `tools/`、后缀 `.py/.ps1` 的 Git 跟踪口径计数：服务端 318 个、客户端 355 个，共 **673**；只算仓库根 `tools/` 则为 246+349=595。服务端另有四个 .sh。总纲写 676；没有为凑数删除、重命名或宣告 676 个都已迁完。

## verify-all 证据契约
证据目录的 `P18_RUN.json` 必须含 `run_id` 及实际双特性分支提交 `heads: {client, server}`；每项在 `cases/<编号>.json` 包含同一轮次、提交、outcome。通过记录另附 kind（physical/simulator/cross-build/static/local-runtime）、method、observed 和 artifacts 数组（证据根内部相对 path 及 SHA-256）；实体记录必含 device、os。固定硬件/触觉项目拒绝用静态或模拟证据冒充。自动比对只证明提供的原始文件与记录相符，不能替代尚未执行的原机测量或协议/玩家回归。

原版索引后续：默认 build-turbo 现在输出 `stock-faithful-catalog-v2` 的 11 件独立资源，包含原样完整 DBList/ActionList 与保序 SQLite。旧九件的记录仅属于前一格式。详见 [动作索引证据](PHASE18_NATIVE_ACTION_INDEX.md)。

**历史脚本清册：**`lint-all --inventory-only --server-root <server> --output <新目录>` 只从两仓 HEAD/固定基线计算 `.py/.ps1` 数量，不运行所列脚本，也不算 AST 或正式验收。服务端检出的同名 `tools/kritika_ctl.py` 只转到已经核对来源和分支的客户端实现，如非同级可设置 P18_CLIENT_ROOT。初次迁移只含两个仍有历史调用的科学图表脚本，保留 5 行兼容转发、全部公开函数与 CLI；没有把其余 671 个基线脚本误写为已迁移。

**任务编年史：** `codex` 实读已烘焙的明文前置图，`heal-quest-cache` 只在新的文件中复原已验证同源索引，`codex-items` 分开核对已注册明文道具定义与原生命名字典的 ID。三者均为离线管理入口，不为角色通关或发奖励。参数见各子命令的 `--help`。

**硬件策略：** `tune-hardware` 亦可显式提供 `--phase18-facts/--phase18-tier/--emit-phase18-plan`。16 个声明目标、真实本机缓存执行与 0 台实体硬件测量请分开阅读：[设备目标和证据](PHASE18_DEVICE_TARGETS.md)。

第 16 个命令 `render-sixway`：从非原版教学场推一步压力投影，生成可控光向的工坊图集和软件 Vulkan 图。见 [六向烟光工作台](PHASE18_SIXWAY_FLOW.md)。

第 17 个命令 `pet-expedition` 只列原版远征、门槛、原始奖励行和两份可选私有原表；不会写角色数据或奖励。见 [宠物远征](PHASE18_PET_EXPEDITION.md)。

第 18 个顶层命令 `quest heal`：依据同一角色已有一次性主线完成回执，在新的私有副本补缺失历史，源文件、奖励和资格不动；须另给原图和两份独立摘要。见 [角色历史恢复](PHASE18_QUEST_HISTORY_RECOVERY.md)。

**原声口型：** `bake-visemes`（第 19 个明确入口）从有权的普通 WAV/Ogg 生成只含时间轴的独立文件；一条指定原声本地播放，不改原音。见 [用法、限定与真实识别错误](PHASE18_VOICE_SYNC.md)。

**家园：** `garden-codex` 是第 20 个明确入口，按有权小包、独立摘要和精确 ID 查看原版生长等级、收藏和物料；不涉及人物存档。见[家园使用与证据](PHASE18_GARDEN_DISPLAY.md)。

### 第 21 个明确子命令：replay

导入、取回、固定收藏、逐帧查看、浏览器观战与 FFmpeg 4K 均只接受机主选择的新版匿名录像；见 [完整命令、实测与未知字段](PHASE18_REPLAY_ARCHIVE.md)。

### 第 22 个明确子命令：build-book

用原目录明文和独立摘要生成非玩家攻略真值库，原包缺失的 31 张道具表不补造。[32 职业、命令及验收](PHASE18_BUILD_GUIDES.md)。

### 第 23 个明确子命令：acoustics

`stock` 审计原注册而不打开声库，`render` 从独立单声源生成真实 WAV 和频谱。见 [回声走廊使用及量测](PHASE18_ACOUSTIC_ROOM.md)。
