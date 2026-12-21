# Phase 18｜隔离体验包

**这是可离线安装/还原的阶段成果，不是 30 柱全绿的商业客户端补丁。** 不登录、不连游戏服务器，不修改任何已安装游戏、真实角色或受保护内容。没有自动安装开机服务，也不需要管理员权限。独立着色器不会自动注入游戏。

1. 先对照外部发布回执里的整个 ZIP 的 SHA-256；再解压到一个新目录。包内另有 `SHA256SUMS.json` 列出每个交付文件（不包含清单自身），便于逐文件检查。
2. Windows 双击 **一键安装Phase18.cmd**。自带 Python Software Foundation 官方 Win32 嵌入式 Python 3.14.11，Windows 自身需支持此运行时；不要求另装 Python、不降低系统脚本或应用保护。默认写到 `%LOCALAPPDATA%\KritikaPhase18\isolated-target`。它在自己的 `kritika_test/p18_assets/shaders` 目录放入本项目自有 DXIL、SPIR-V 和 MSL 源码。
3. 覆盖已有同名隔离资料前，会把要改的原始字节、路径、旧/新 SHA-256 及事务清单存入隔壁 `cold-backups`。未有旧文件则记为“原来不存在”。冷备不是整个商业游戏，真实已安装的游戏本来就没有被更改。
4. 双击 **一键还原原版.cmd** 回到这次写入前的隔离状态。不会强制抹掉安装后另行修改的文件。安装/还原回执会显示在窗口里。使用者手工加进目录的其他文件原样保留。
5. 手动预览：`runtime\python.exe -I phase18_delivery.py install`。也可用 Python 3.11+ 在 Linux/macOS 执行同一入口；`--target <全新目录>` 与 `--backups <另一个目录>` 必须分开。没有 `--apply` 不会写数据。不要选择真实游戏目录，非空且没有本期独立标记的目标会拒绝。
6. 若压缩包附带“体验”目录，摄影台 HTML 可离线打开，APK 是本项目独立练习应用的调试签名构建，不是整款游戏或商店上架包；MP4/WAV 是自建演示。Linux 运行结果、Windows 交叉构建和源码结构审核都不能代表实体手机、Windows 显卡或苹果设备实测。

Windows Python 原来源：[PSF Python 3.14.11 发行页](https://www.python.org/downloads/release/python-31411/)。原始 ZIP SHA‑256：`f1543601436a99754e06c366269424551fe78fd204a17d08b159ff6e64ac0128`，许可证及原版依赖声明随 `runtime` 保留。本项目并非 PSF、原版游戏发行商或引擎厂商的官方发布。
