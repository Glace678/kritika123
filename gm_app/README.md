# Kritika GM｜独立桌面与 PWA 实时管理端

此目录包含原生 Windows 桌面客户端 `KritikaGM.cs`（C# 5 / `.NET Framework 4.0+`，零外部依赖，`/warnaserror` 零告警编译）、高 DPI 清单与一键构建脚本。

## 一键启动（支持只读观察 / 全功能 GM 读写双模式）

1. **启动服务端**：
   - 全功能 GM 读写 + 公平性自动处置 + 23 图水域导航：直接双击 `kritika_test\tools\启动服务端_GM管理模式.cmd`，或手动运行：
     ```powershell
     powershell -NoProfile -File .\manage-server.ps1 -Action Start -Phase9 -Guard -Aoi -CheckDamage -AdminPort 28080 -AdminWrite -FairPlayEnforce -NavFile ..\data\water_zones_nav.json
     ```
   - 若只需纯只读监控模式，去掉 `-AdminWrite` 与 `-FairPlayEnforce` 即可；
   - 若需局域网跨机管理，追加 `-AdminBind 0.0.0.0 -AdminAllow 192.168.1.0/24`（请按实际内网网段填写）。
2. **连接 GM 管理 App**：
   - 双击根目录 `疾风之刃GM管理端.lnk`（或 `kritika_test\KritikaGM.exe`），也可直接在手机/浏览器打开 `http://127.0.0.1:28080/` 使用内置离线 PWA；
   - 输入本次启动控制台打印的随机管理员口令（`admin`）即可登录。

## 功能概览（10 大模块）

- **10 个实时视图**：运行总览（含实时曲线 & Windows 内存采样）、在线会话、角色档案（双击查背包）、公平性记录、参数倍率、活跃场景、备份校验（双击逐块 SHA-256 核验）、访问审计、补丁清单、封禁列表。
- **全功能 GM 实时操作（启用 `-AdminWrite` 后自动解锁，全部记录至不可篡改 SHA-256 链式审计表 `p9_admin_audit_log`）**：
  - 编辑角色（等级/经验/金币/点券/VIP）+ **一键回滚令牌撤销**；
  - GM 邮件发放（支持单人或 `0=全服` 群发金币/道具）+ 未领邮件撤回；
  - 全服经验/掉落/金币/强化/团本/水域/垂钓/疲劳与公平性阈值 **零重启热更新 + 重启持久化**；
  - 在线踢人下线、禁言/解禁、全服公告广播；
  - 账号/角色/IP 临时或永久停权封禁（登录网关实时拦截）+ 一键解封；
  - SaveGuardian 一键在线去重 WAL 备份快照（`SUPER_ADMIN`）。
