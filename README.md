# 疾风之刃本地覆盖包
此仓只提供自写启动器、配置与三个单机 Lua 公式，不附游戏、不替换可执行文件，不创建或复制 1.15 GB 的 UI 目录，不安装后台诊断探针。需要已经安装的本地 Windows 客户端和**匹配的本机服务端**。不要将本包用于在线服务。

## 安装、预览和回退
关闭游戏和启动器，在此仓根目录打开 PowerShell。示例使用现有安装的根目录（含 `kritika_test`、`Resource`），不是本仓的目录：
```powershell
.\apply-to-local.ps1 -GameRoot 'E:\疾风之刃' -DryRun
.\apply-to-local.ps1 -GameRoot 'E:\疾风之刃'
```
预览不写盘。正式安装先核对文件清单及 SHA‑256，再备份并逐一安装；原有账号设置只在本机备份/保留。全新安装会使用空白登录模板，不会复制仓库历史版本的登录字段。**不要将备份目录或私人 systemconfig.xml 发送给他人。** 保存脚本回显的完整备份目录。回滚先预览再执行：
```powershell
.\rollback-local.ps1 -GameRoot 'E:\疾风之刃' -BackupDir '<本次备份的完整路径>' -DryRun
.\rollback-local.ps1 -GameRoot 'E:\疾风之刃' -BackupDir '<本次备份的完整路径>'
```
安装后自己修改过的文件会触发冲突保护，不会被静默覆盖。先备份自己的新修改，再人工决定保留哪个版本。要用 vanilla 服务端，先回滚单机 Lua 覆盖，再切换服务端配置，不要混用价格曲线。

## 正常启动与诊断
双击 `kritika_test/启动游戏.cmd`。启动器首先检查本机三个监听端口，然后在启动游戏前修复 `option.xml` 真正的 XML 节点。不会启动第二个同路径客户端，默认不抢焦点、不合成跳片头按键。默认关闭重复的 UI 与 Debug 日志。需要排障时请先备份正式配置并在本机使用 `systemconfig.diag.xml`，复测后切回；不要上传含账号信息的日志。端口可连不代表游戏全部业务已准备好。

`set-resolution.ps1` 可单独用 `-DryRun` 检查，或显式 `-Width 1280 -Height 720`。它按 XML 节点而不是文件大小修复 `/allm/Option/Resolution` 与 `ScreenMode`；合法的其它设置予以保留。只用可解析的备份恢复损坏文件。维持本机现有质量/纹理设置，不凭静态字符串乱改显卡参数。

## 已实测与仍需 Windows 确认的部分
- PowerShell 7 在 Linux 隔离目录实际通过：哈希校验、干跑不写盘、保留合成登录、安装、拒绝覆盖安装后的修改、精确回滚、删除本包创建的文件、反复运行、240+ KiB UTF‑16 缺标签与错误 XML 回退。
- 本机只读核验：`python tools/inspect-local-ui.py --self-test --swf <已有Main.swf> --exe <已有JFZR.exe>`。本次文件为 1,069,433 字节 CWS v8，展开 4,424,665 字节；根时间轴 1 帧、40 fps 元数据、1,855 个 Sprite 和 1,855 个初始化动作。没有 `__codexProbe` 字面标记。这个“40”是动画文件头，不是游戏实际帧率。可执行文件中找到了 `main.swf`、`uilogenable` 和 `uilogfilebasename` 配置字符串。
- 静态证据能排除“该原始 SWF 含这个命名的刷屏探针”；不能独立证实当年的空白界面只由某一原因导致。需要在真实 Windows/D3D9 依次执行：两次启停检查原本丢失的设置；登录、选角、返回村镇；确认 HUD、背包、技能、商城和副本结算可见、可点击；检查无重复客户端及异常日志增长。此仓不宣称这些 Windows 画面已目测。
- 二期的两个本地客户端 Lua 与匹配服务端的 17,781 个已测数值向量相同；这不是“游戏所有原版公式都已验证”。其中高强保底为服务端判定；没有证据表明老 UI 会显示新的自写概率函数。

### 客户端二期：安装回归与只读诊断
- 全新 Git 检出后运行 `powershell.exe -NoProfile -File tools/test-overlay.ps1`（Windows PowerShell 5.1），或用 `pwsh -NoProfile -File tools/test-overlay.ps1` 检查 PowerShell 7 环境。它会再以 autocrlf=true 克隆当前**已提交的 HEAD**，只向临时夹具安装和回滚，不启动游戏。
- [UI 根因证据与 Windows 验收矩阵](docs/UI_ROOT_CAUSE_ANALYSIS.md) · [性能配置与读写位置](docs/CLIENT_PERFORMANCE_TUNING.md) · [本地归档只读检查](docs/ARCHIVE_INDEX_INSPECTION.md)。
- 分析器仅操作所有者授权的本地文件；公开仓不包含可执行文件、游戏素材或测试存档。

### 客户端三期
- [公式对照与分解费修正](docs/OVERLAY_FORMULA_PARITY.md)：只用 Python 标准库复跑；单机商店卖价不再污染分解预览。
- [城镇/养成 Scaleform 事件图谱](docs/SCALEFORM_UI_EVENT_GRAPH.md)：区分包装器、宿主载荷、注册回调和动态未知项。
- [Windows 只读环境预检](docs/WINDOWS_PREFLIGHT.md)：独立运行诊断，或在启动器中显式加上 `-Preflight`。不依赖网络，不上传日志；监听检测只连接本机回环。

### 客户端四期：本机性能配置与复核
- [三档、覆盖层构建、Windows A/B 和实测边界](docs/PHASE4_ENGINE_PERF_AND_PHYSX.md)。默认安装不改系统刷新率，不安装资源原件或生成后的覆盖目录。
