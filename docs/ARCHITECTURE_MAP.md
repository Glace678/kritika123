# 从玩家操作找到客户端实现

| 从哪里进入 | 主要实现 | 边界 |
|---|---|---|
| Windows 启动器 | `kritika_test/tools/KritikaLauncher.cs`、同目录构建脚本 | 选择档位、连接目标、客户端生灭、窗口和温控；保持既有参数 |
| GM 界面 | `gm_app/KritikaGM.cs`、`gm_app/build-gm-app.ps1` | 操作员窗口，不应把控制面直接暴露到公网 |
| 模型预览 | `model_viewer_upgrade/zenith_view.js` | `zenith_geometry.py` 注册模块路由；预览画面不是原版游戏实机证据 |
| 原生物理 | `engine_physics_next/Makefile` | `world.cpp`、`convex.cpp` 以及同目录 ABI；编译保留严格浮点设置 |
| 安卓触摸 | `cross_platform_runtimes/android/input/` | 核心手势不依赖界面框架，Android 视图连接实际输入 |
| 配置覆盖 | `kritika_test/profiles/`、`Resource/` | 松散覆盖优先；原包保留，不改原版技能判定 |

检查语法和尺度使用 `tools/readability_lint.py`。需真实图形设备、触控、温度或电源计量时，保留其验证环境说明，不可用模拟值代替。

## 在哪里改 Windows 工具

- 启动顺序与原有 CLI：`kritika_test/tools/KritikaLauncher.cs`。Win32 接口在 `Launcher/Win32Interop.cs`，适配器在 `Launcher/HardwareProbe.cs`，热控在 `Launcher/ThermalGovernor.cs`，本地服归属与停止规则在 `Launcher/ServerBootstrap.cs` 和 `Launcher/ServerControl.cs`。
- GM 入口：`gm_app/KritikaGM.cs`。连接和授权在 `gm_app/GM/GmApiClient.cs`，主窗布局在 `GmMainForm.cs`，事件读取在 `GmEventStream.cs`，练习表在 `GmPracticePanel.cs`。
- 四个构建/校验入口都使用同级 `KritikaLauncher.sources` 或 `KritikaGM.sources`。添加源码时只改对应清单；部署相关的启动器源码还需更新 `overlay.sha256`。

**找工坊画面：**从 `model_viewer_upgrade/zenith_view.js` 进按钮事件，镜头看 `zenith_view_camera.js`，视口数据上传看 `zenith_view_viewport.js`，画面合成看 `zenith_view_optics_pass.js` / `zenith_view_surface_pass.js`。地图入口 `zenith_stream_map.js`，选图及预读看 `zenith_stream_catalog.js`，坐标看 `zenith_stream_project.js`，地图画面看 `zenith_stream_display.js`。Python 服务只允许两份固定模块清单。四个真实浏览器帧的前后对照见 `PHASE18_WORKSHOP_MODULES.md`。

**构建、资源安装、还原、语言、硬件与真值核查：**从 `tools/kritika_ctl.py` 开始。语言看 `tools/common/p18_language.py`，磁盘变更和冷备看 `p18_files.py`，原表索引看 `p18_stock_assets.py`，着色器看 `p18_shaders.py`，证据和双仓门禁看 `p18_qa.py`。使用范围与未验证项见 `PHASE18_OPERATIONS.md`。

### 自有几何、姿态与回滚

[带孔道具剖面](PHASE18_PROP_SECTIONS.md)：原生半边几何、体积惯量与本机展示。 [倒带与幽灵](PHASE18_TIMEBOX_AND_FOOT_IK.md)：独立 60 Hz Java 所有者、原生 DLR1 复算、专用 SQLite 录像及非战斗双足 IK。均不修改正式会话或游戏资产。


## Phase 20 快查

- 私有 XML 审计：`python tools/kritika_ctl.py build-turbo --xml-source <Database> --audit-only --output <新 JSON>`。实装不带 `--audit-only`，输出为全新覆盖目录。编译器、逐字段回读器与同文件显式类型证据位于 `kritika_test/tools/sbf4_*.py`；损坏 XML 和有歧义的字段不跳过。该命令不安装、不更改来源。
- 启动预读：`kritika_test/tools/Launcher/AssetPrewarmer.cs` 在独立低优先线程按预算读取，保留热、超时、重解析点和取消边界。没有原游戏 Windows 冷启动测量时，不得承诺秒数。
- 字幕和 F9：`native_runtime_bridge/camera_director/coulomb_damage_hud.hpp` 负责排版；`model_viewer_upgrade/p18_sparring/perf_hud.js` 负责实际绘图，`perf_meter.js` 保留完整采样和导出。夹具位于 `tools/tests_p20/`，不能替代原生或浏览器性能测量。

### Phase 20：核对来源与两年市场账本
- `tools/kritika_ctl.py economy-sources --database STATIC.sqlite` 只读静态输入，区分装备、商店、按级任务金、NPC 掉落组件及拆解材料。非空金币字段并不说明该物品能掉落。
- `economy-bake --days 365|730` 与旧采样及年度前缀兼容；`economy-stock-ledger --inputs 报价.json --output 新目录 --days 730` 使用服务端报价器的独立输出，生成每日和逐合成角色 CSV。
- 查看 CPI 时同时查看三个商品各自的成交天数和沿用报价次数。没有成交的商品按旧价显示，不可据总指数宣布全部篮子真实达标。模拟参数不改变原游戏。

### Phase 20：哪些结果可用，哪些还不能算通过

- **全量新资源包**：`kritika_test/tools/sbf4_audit.py` 区分二进制回读失败和
  `needs_source_contract`。后者表示二进制能回读，但原始数字曾被补零、截断、绕回或只消耗前缀，
  没有原生证据就不能宣称保真。`compile_sbf4.py --batch --all-xml` 不发布这样的整包。
  单份和旧热包兼容入口未改；独立合成测试为 `tools/tests_p20/numeric_source_gate.py`。
- **怪物与经济**：`tools/kritika_ctl.py npc-static-intents` 只核对同源怪物、距离、
  权重、动作与时长的静态关系，不证明真实前摇或命中。`economy-stock-ledger` 保留原有
  两份账本，并给出 `prices.csv` 的逐日各品类成交量与价格。名义 CPI 含沿用价，
  `price_coverage` 单列每日有成交的固定子篮子及它在基期的份额；二者都不能代替实服通胀测量。
- **原生设置与耗电**：设置中心“操作与快捷键”将前台热键偏好存入玩家启动器配置，
  不写入游戏 `option.xml`。未保存偏好时默认开启，托盘可切换本次会话。
  `FramePacingGovernor` 根据真实供电变化与温控决定前台优先级，未知读数沿用上次，
  后台 EcoQoS 日志只记录实际 API 结果。优先级不是实际 FPS 或电池功耗。
- **自有物理**：滨水样例的堆分配见证器分开收集和报告原始 72 帧样本，保留正对照；
  64 字幕网格仍按既有回退顺序就近占空位。Linux 的时延、帧字段及堆样本不能替代 Windows 真机。

### 统一运维入口

从 `tools/kritika_ctl.py --help` 开始。八个常用入口是 switch-lang、rollback、build-turbo、bake-shaders、install、tune-hardware、lint-all 和 verify-all；其他原有工坊命令保留原名。按选中的命令族才加载依赖，因此无图像/科学计算包的 Python 仍可预览、还原和选档。工坊专用依赖缺失会报告模块名并返回非零。`verify-all --plan` 仅列计划，不能代替实机完整模式；硬件策略建议不是设备实测。
