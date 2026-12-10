# Windows 11：本地只读预检与可选启动护航

在覆层**安装后**用 Windows PowerShell 5.1 运行：

```powershell
.\kritika_test\diagnose-local-env.ps1 -GameRoot 'E:\疾风之刃' -Json
.\kritika_test\start-local-game.ps1 -Preflight
```

`GameRoot` 是含 `kritika_test` 和 `Resource` 的安装根，不是仓库或客户端子目录。独立预检不启动/停止任何进程，不修复文件，不触碰登录信息，不测试远端地址。发现确定故障时退出 2，语法/自检失败非零；`unknown` 表示当前环境不能核实，不能当作通过。自检 `-SelfTest` 使用合成输入，不访问主机、显示或游戏目录。

1. 只连 `127.0.0.1:3331/3332/3333`；即使配置里出现外网目标也不对其连接。WorldList 检查世界状态地址；systemconfig 检查网关、发布方及地址类节点；PatchConfig 的常规 `[World] Current=2` 是数字选择器，不是 IP，另查 URL/地址项。基线 PatchConfig.ini 的两个 BOM 字节已被替换字符破坏，且 CRLF 字节交错；随包的文件保留原有 en-en 和 World 2 两个值，恢复 UTF-16LE BOM 与正确换行。报告不回显本地账号。
2. option.xml 需 UTF-16LE BOM、唯一根及唯一 Option/Resolution/ScreenMode；禁用 DTD。用默认 D3D9 适配器的显示模式检查。窗口模式 0 应不大于当前桌面，不要求窗口尺寸是全屏枚举值；模式 1 对照当前显示格式的独占模式列表；其它枚举不猜。出错/无桌面会返回 unknown，不造出支持列表。
3. 检查实际服务布局 `ser/runtime/bin/java.exe`、`ser/app/server.jar`、`ser/data/jfzr.db`；不运行上述二进制、不打开数据库。Windows 以打开已有日志目录并申请 `FILE_ADD_FILE` 权限判断是否可写，不创建探测文件，不能保证日后磁盘空间或 ACL 不变。
4. 客户端最近日志仅读尾部至多 64 KiB，返回 D3D9、异常、致命和错误关键词次数；不输出文件名、路径或原始日志。自己的配置或日志不要附到公开 issue。
5. 默认启动行为不变。`-Preflight` 在已有本机服务器启动和原有窗口配置修复后、游戏进程真正启动前调用预检；有确定错误或 D3D9 未确认则不启动。退出后再取一次脱敏的最新日志摘要。独立诊断本身不会帮你修复或启动服务器。

`tools/test-overlay.ps1` 在临时目录中核验 BOM/CRLF、ASCII 批处理、解析树、带 autocrlf 的全新克隆、清单、变更冲突和逐字节回滚；另覆盖校验后的安装版预检、自测、外网残留拒绝、不写目录和不泄露夹具登录。Windows 上另外以真正的 5.1 解释器独立解析；Linux 的 pwsh 报告该项不可用，不冒充真机 Windows。

运行 `set-resolution.ps1` 时，若当前设置损坏，默认优先尝试 `option.sm1.bak`，再尝试脚本上次正常修复留下的 `option.xml.before-repair.bak`；显式 `-Fallback` 只使用指定文件。成功恢复会另存损坏原件，不覆盖用于恢复的备份；没有有效备份则保持原件不动。原生启动器不使用这项新的 PowerShell 恢复路径。

**人工边界：** 即使模式检查通过，也不能替代 Windows 11 上用实际驱动、DPI 和显示器验证 D3D9 创建设备、窗口有画面、选角/进图、九类 UI 的可视与点击；多显示器或强制指定非默认适配器的机器需要实机复验。
