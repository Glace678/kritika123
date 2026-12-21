# Phase 18 原生语言包：可验证的切换和恢复

机主指定的私有语言库提供 16 个独立 ZIP 和另一组全语种分片。本次逐包读取 16 个独立 ZIP，不下载或展开组合分片，不执行包内脚本。仓库只包含大小、摘要和处理代码，没有翻译正文、游戏原件或私有网盘链接。

16 个归档合计 **100,753,478 字节**。每个 ZIP 整体、其中对应的 `FontConfig_<标签>.txt` 和 `ItemName_<小写标签>` 都与该语言库的既有 SHA-256 清单一致。逐流验证的两个游戏成员合计 **1,033,271,945 字节**，从未一次性整体解压；字体配置必须有正确的语言节标记，物品名文件必须有原生 SQLite 头。日语源节标记是 `ja-jp`，与 `ja-JP` 是同一语言标签，仅比较时忽略 ASCII 大小写，不改原件。

语言：de-DE、en-EN、es-ES、fr-FR、id-ID、it-IT、ja-JP、ko-KR、pl-PL、pt-BR、ru-RU、th-TH、tr-TR、vi-VN、zh-Hans、zh-Hant。拼写沿用本版本的文件名，不凭惯例把 en-EN 改成 en-US。

## 正常使用
从客户端仓库目录执行。在替换游戏使用中的资源前正常退出游戏。每次只操作用户显式选择的一种语言：
- 只验包：`python tools/kritika_ctl.py switch-lang --locale ja-JP --archive <本机日语ZIP> --verify-only`。
- 预览：同一命令去掉 `--verify-only`，添加 `--game-root <包含kritika_test的目录>`。
- 写入：在预览命令后添加 `--backup-root <游戏目录之外的私有目录> --apply`。输出的 `backup` 是本次恢复凭据。没有外网下载、没有修改原版默认 FontConfig.txt、world、认证、保护或可执行文件。
- 还原：`python tools/kritika_ctl.py rollback --game-root <同一个游戏根> --backup <本次输出目录> --apply`。去掉 `--apply` 仅预检。
- 如果目标在安装后经手工编辑，恢复会拒绝覆盖；先保全并核对自己的改动。恢复使用受限资源清单、每项旧/新摘要和冷备原始字节；操作由 OS 文件锁串行，进程中断时锁会释放。

## 实测与边界
机主提供的全量文件名清单确证 `kritika_test/PatchConfig.ini`、`kritika_test/ItemName_*` 以及 `kritika_test/resource/Common/Database/FontConfig_*.txt` 的布局。以原始 Windows UTF-16LE/BOM/CRLF 配置的隔离副本实测：英语改为日语时只有 [Language] 下 Current 的语言代码字节变化，保留 [World]；日语配置及 SQLite 用实际 ZIP 落盘读回，SQLite 的原生 schema 只读可见 160 张表。主动改动目标文件时恢复确实拒绝；移除测试改动后，原文件逐字节还原，本次新增文件删除。没有启动 Windows 原版进程，没有据此声称 16 种语言均在实体设备显示正确、口型同步或不存在翻译错误。
