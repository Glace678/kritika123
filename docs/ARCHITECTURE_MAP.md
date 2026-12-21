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
