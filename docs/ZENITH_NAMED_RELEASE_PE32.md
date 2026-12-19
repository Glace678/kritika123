# Windows 发布名与 PE32 静态复核

本轮只复核我们从源码生成的「疾风之刃.exe」「KritikaGM.exe」「p14_zenith_bridge.dll」。不替换、不分发原版 JFZR.exe 或任何游戏素材。

在隔离 Linux 工具链完成三轮独立冷编，三份产物分别逐字节一致。启动器与管理端为 i386 PE32，系统头和子系统头均为 4.0；原生桥均为 5.1。逐个导入复核没有发现 XP 之后的静态入口。使用更新的 GCC 14 作为反例时，校验器仍因导入 GetThreadId 拒绝。原生桥新增地形相机入口后现在应有恰好 45 个命名导出；老 44 项 SDK 不再被误认为本轮发布 ABI。

重复核验使用服务端 tools/test_zenith_windows.py，参数 --launcher、--gm、--bridge 分别指向自写启动器、管理端和桥。静态通过不代表 Windows XP 或 Windows 11 已运行，更不代表原客户端材质与完整游戏路径通过。两个 Windows 平台仍须原机复验。
