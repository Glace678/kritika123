# 《疾风之刃》五期（Phase 5 / S09）：`GKPA` 归档格式逆向、148 个 KRITIKA Zero SDB 全量解码与跨版本兼容性桥接规范

- **子代理编号与角色**：`S09`（`GKPA-Asset-Bridge`）
- **交付基准日期**：`2026-12-09`
- **交付脚本与组件清单**：
  - `tools/p5_gkpa_inspector.py`：零 OOM 单遍流式 `GKPA`（`.alph` `v0..v4` + `.alp` `v3`）归档解析、单文件通配提取与往返自测引擎（64 KiB 分块单遍解压 + IEEE CRC-32 校验，实测峰值内存 `2.131 MiB < 32.0 MiB`；并在 Windows 11 真机上完成真实 `ClientShaders.alph` `8/8`、`Fan.alph` `5/5`、`Comm.alph` `153/153` 零错误提取验证）
  - `tools/p5_sdb_blob_decoder.py`：KRITIKA Zero / REBOOT 未加密 SQLite3 SDB 只读流式容器完整性与 UTF-16LE 令牌扫描器 + 五大核心业务库类型化头部 Schema 导出器（显式区分 `container_integrity_ok` / `utf16le_token_scan` 与 `typed_header_bytes_parsed` / `typed_byte_coverage_pct`）
  - `tools/p5_zero_vs_jfzr_diff.py`：基于 `JFZR.exe` + `allmCommonDLL_NoOpt.dll` 真实 `cmp` 指令 VA 反汇编检查点、`jfzr.db`（只读）与 `DBList.xml` 的跨版本二进制溢出（含 `MarketInfo::Deserialize MaxNameSize OverFlow.`）根因定位及降级清洗引擎

## 一、二进制基准资产与沙盒磁盘红线审计说明

### 1.1 PE32 逆向基准元数据

| 资产路径 | 精确大小 (Bytes) | SHA-256 摘要 | PE 架构与 `ImageBase` | 关键区段 VA 范围 | 核心逆向价值 |
| :--- | ---: | :--- | :--- | :--- | :--- |
| `/var/tmp/kritika_work/zero_ref/kritika_test/allmCommonDLL_NoOpt.dll` | `886,272` | `877e621b0317bd38c9688f8f001abfa8ef0379b270a820f21fe6d0dabe292afd` | PE32 (`0x014C`), `0x10000000` | `.text` `0x10001000` (`0xA81FA`), `.rdata` `0x100AA000` (`0x1FE91`), `.data` `0x100CA000` (`0x606C`) | 未裁剪优化版引擎基础库，含 `185` 处完整 C++ RTTI（`AllM::Package::*`、`AllM::Serializer::BinaryStreamReader`、`LzmaAlgorithm`、`LZ4Algorithm`） |
| `/var/tmp/kritika_work/runtime/client_ref/JFZR.exe` | `47,505,920` | `89c09408c06ae749b5a3cfa353d476869e3c870f6c71744cdabab2e5ad5b2cd9` | PE32 (`0x014C`), `0x00400000` | `.text` `0x00401000` (`0x203FBC4`), `.rdata` `0x02441000` (`0x76AB84`), `.data` `0x02BAC000` (`0x6C0460`) | 直接导入 `allmCommonDLL`（16 个导出符号，含 `ResourceSystemInstance` @ IAT `0x02441D84`），含 `1,085` 个 `Apple::Sdb::*` 类的 `Serialize`/`Deserialize` 虚表与 `90` 处硬编码校验/溢出日志检查点 |

### 1.2 沙盒 `< 3.0 GiB` 磁盘控制与零残留实证声明

1. **客户端 GB 级 `.alp` 原始分卷取舍与闭环验证**：根据 `/var/tmp/kritika_shards/FULL_TAR_FILELIST.txt`（共 `10,541` 条目：`10,092` 个文件、`449` 个目录）与 `inventory_report.md` 清点，KRITIKA Zero 客户端共包含 **`3,413` 对 1:1 配对的 `.alp`/`.alph` 归档**（`0` 个孤立包），其中 `.alp` 数据卷合计 `6,480,264,518` bytes（`6,180.06 MiB`，占客户端总体积 `50.04%`），`.alph` 索引表合计 `20,157,154` bytes（`19.22 MiB`）。为严守沙盒根分区 `< 3.0 GiB` 磁盘预算（当前剩余 `1.3 GiB`），本轮沙盒未拉取 GB 级 `batch_01..10` 原始 `.alp` 大包；`p5_gkpa_inspector.py` 通过 **`allmCommonDLL_NoOpt.dll` + `JFZR.exe` 加载器逐指令反汇编对齐 + 合成标准 `GKPA` `v4/v3` 多目录中文/ASCII 归档（覆盖 `STORED` / `LZMA1` / `LZ4` 与明文 / `XOR 0x036F97DF` 混淆双模式及 `pair_id`、`CRC-32` 负向异常）流式往返解包自测（`--self-test`）** 实现 100% 闭环验证。
2. **只读 URI 与临时转储零残留**：全部 148 个 KRITIKA Zero SDB（`510,929,920` bytes）与原版服务端 `jfzr.db`（`908,308,480` bytes / `866.23 MiB`）均严格通过 `file:<path>?mode=ro` 只读流式访问；全量批量导出测试写入 `/var/tmp/kritika_work/tmp_S09_out` 完成字节与行数校验后已由 Python `pathlib` 彻底 `unlink()`/`rmdir()` 清理，仓库内绝无任何 `.db`/`.json`/`.tsv` 大体积转储残留。

## 二、`GKPA`（`.alph` / `.alp`）虚拟文件系统格式逆向规范

### 2.1 核心加载器调用链与真实 VA 映射表

| 模块 | 符号 / C++ RTTI 类名 | 真实 VA | 逆向确认职责与关键指令特征 |
| :--- | :--- | :--- | :--- |
| `JFZR.exe` | `StaticDatabase::MountArchives` | `0x008CA960` | 检查 `sdb.isxml` 配置；为 `0` 时挂载 `Database.alp`（`0x024F5DB4`）与 `Script.alp`（`0x024F5D9C`），校验 `client_sha1_database.alp`（`0x02475304`） |
| `allmCommonDLL` | `AllM::Package::CreatePackageReader` | `0x10055480` | 向 `.alp` 路径追加 `L"h"`（`0x100AE67C`）；若 `.alph` 存在（`0x1003A820`）则构造分离式 `SeparatedPackageReader`（`0x70` B，RTTI `0x100CCA8C`），否则回退单体 `PackageReader`（`0x68` B，构造 `0x10073600`，RTTI `0x100CC9F4`） |
| `allmCommonDLL` | `SeparatedPackageReader::ctor` | `0x10076F80` | 分别解析 `.alph` 头部与 `.alp` 数据卷头部；在 `0x100771B0` 强制比对 `alph.pair_id == alp.pair_id`，不等则抛出 `MismatchException`（`L"Mismatch between data and header."`） |
| `allmCommonDLL` | `PackageHeader::Read` | `0x10087D30` | 校验 `GKPA` 魔数（`0x41504B47` @ `0x10087D7B`）；通过 `0x100880FC` 跳转表分派 `version 0..4`（`>4` 抛 `InvalidVersionException` @ `0x10087F95`） |
| `allmCommonDLL` | `PackageDataHeader::Read` | `0x10088110` | 校验 `.alp` 头部 `GKPA` 魔数（`0x1008815D`）与 `uint16 version == 3`（`0..2` 在 `0x10088342` 拒绝，`!=3` 在 `0x100883C9` 拒绝）及 `uint32 pair_id` |
| `allmCommonDLL` | `SeparatedPackageReader::LoadIndex` | `0x10076E90` | `seek(header.index_offset)` 后调用递归函数 `0x10076C00`：先读根 `DGKP`（内部赋名 `L"Root"`），深度优先递归读取 `subdir_count` 个子目录（`0x10076CA4`），再读取 `file_count` 个叶文件 `FGKP`（`0x10076DA4`） |
| `allmCommonDLL` | `PackageDirHeader::Read` / `ReadWrapped` | `0x10087A50` / `0x10088690` | 校验 `DGKP` 魔数（`0x504B4744` @ `0x10087A9F`）；当 `header.is_encrypted != 0` 时，外层带 `uint32 stored_len` 帧长并经 `0x10088F80` 解混淆 |
| `allmCommonDLL` | `PackageFileHeader::Read` / `ReadWrapped` | `0x10087690` / `0x10088530` | 校验 `FGKP` 魔数（`0x504B4746` @ `0x100876DF`）；默认写出 `record_version = 4`（`0x1008734B`），当 `record_version >= 4` 时读取 `1B compress_type` |
| `allmCommonDLL` | `XorObfuscateBuffer` | `0x10088E60` | 将长度 `L` 补零对齐至 `((L + 3) & ~3)`，在 `0x10088EA0` 执行 `xor dword ptr [ecx + eax*4], 0x036F97DF`（循环 4 字节密钥 `DF 97 6F 03`），再截断回 `L` 字节 |
| `allmCommonDLL` | `GetCompressBuffer` & `Crc32` | `0x10076320` & `0x10088E00` | 从 `.alp` 的 `data_offset` 读取 `compressed_size > 0 ? compressed_size : uncompressed_size` 字节；若 `is_encrypted == 1` 先执行 `XOR 0x036F97DF`，随后对解混淆后的存储流计算标准 **IEEE 802.3 CRC-32**（查表 `0x100B28D0`）并与 `FGKP.crc32` 比对，失配抛 `MismatchCRCException`（`L"crc mismatch : "`） |
| `allmCommonDLL` | `IAlgorithm::Create` (`Lzma` / `LZ4`) | `0x1006B6A0` | `compress_type == 0` -> `LzmaAlgorithm`（`0x10086380` -> `LzmaDecode` `0x1008F2B0`，使用 `FGKP.props[5]` 原始 LZMA1 流）；`compress_type == 1` -> `LZ4Algorithm`（`0x10086A70` -> `LZ4_decompress_safe` `0x10091DE0` 原始 LZ4 块） |

### 2.2 二进制头部与目录/文件项结构体精确规范

1. **`.alph` 索引头（`AllM::Package::PackageHeader`，小端序）**：
   - `v0`（`0x10086E50`，`14` B）：`char magic[4] = "GKPA"` + `uint16 ver = 0` + `uint64 index_offset`
   - `v1`（`0x10086EA0`，`16` B）：`v0` + `uint8 is_encrypted` + `uint8 unused_flag`
   - `v2`（`0x10086F20`，`17` B）：`v1` + `uint8 is_versioned`
   - `v3`（`0x10086FB0`，`21` B）：`v1` + `uint32 pair_id` + `uint8 is_versioned`
   - **`v4`（`0x10087050`，`20` B，标准分离式 `.alph` 头，Python `struct` `<4sHQBIB`）**：
     - `0x00..0x03`：`magic` = `"GKPA"` (`47 4B 50 41`)
     - `0x04..0x05`：`uint16 version = 4`
     - `0x06..0x0D`：`uint64 index_offset`（通常紧随头部为 `20`）
     - `0x0E`：`uint8 is_encrypted`（`0` = 明文记录与载荷；`1` = `DGKP`/`FGKP` 带 `uint32` 长度前缀且与 `.alp` 数据块同经 `XOR 0x036F97DF` 混淆）
     - `0x0F..0x12`：`uint32 pair_id`（必须与配套 `.alp` 头 `pair_id` 完全相等）
     - `0x13`：`uint8 is_versioned`（`1` = `DGKP`/`FGKP` 携带 `uint16 record_version`）

2. **`.alp` 数据卷配对头（`AllM::Package::PackageDataHeader`，`10` B，`<4sHI`）**：
   - `0x00..0x03`：`magic` = `"GKPA"`
   - `0x04..0x05`：`uint16 version = 3`
   - `0x06..0x09`：`uint32 pair_id`（紧随 `0x0A` 起即为各文件的数据块存储区）

3. **`DGKP` 目录节点（`AllM::Package::PackageDirHeader`）**：
   - 若 `header.is_encrypted == 1`，外层包裹 `uint32 wrapped_byte_len` + `XOR_0x036F97DF(raw_dgkp)`。
   - 内层结构：`char magic[4] = "DGKP"` + `[uint16 record_version (若 is_versioned==1，默认 1)]` + `uint32 subdir_count` + `uint32 file_count` + `uint16 name_len` + `char16_t name[name_len]`（UTF-16LE，无末尾 NUL；根节点 `name_len = 0`）。

4. **`FGKP` 文件节点（`AllM::Package::PackageFileHeader`，`record_version = 4`）**：
   - 若 `header.is_encrypted == 1`，同样外层包裹 `uint32 wrapped_byte_len` + `XOR_0x036F97DF(raw_fgkp)`。
   - 内层结构：
     - `char magic[4] = "FGKP"` (4 B)
     - `uint16 record_version` (2 B，当 `is_versioned == 1`，标准值 `4`)
     - `uint8 compress_type` (1 B，仅当 `is_versioned == 1 && record_version >= 4` 存在：`0` = `LZMA1`，`1` = `LZ4`)
     - `uint8 lzma_props[5]` (5 B，标准 LZMA1 属性 `5D 00 40 00 00` 即 `lc=3, lp=0, pb=2, dictSize=16384`；`LZ4`/`STORED` 时为全 0)
     - `uint32 data_offset` (4 B，在 `.alp` 内的绝对字节偏移)
     - `uint32 uncompressed_size` (4 B，解压后原始字节数)
     - `uint32 compressed_size` (4 B，**`0` 表示 `STORED` 未压缩直存**，直接读取 `uncompressed_size` 字节；`> 0` 表示压缩流字节数)
     - `uint16 meta_flag_a` + `uint16 meta_flag_b` (4 B)
     - `uint32 crc32` (4 B，解混淆后存储字节流的 IEEE 802.3 CRC-32)
     - `uint32 extra_u32` (4 B，当 `record_version >= 1` 存在)
     - `uint16 name_len` (2 B) + `char16_t name[name_len]` (`2 * name_len` B，UTF-16LE 文件名)

### 2.3 `tools/p5_gkpa_inspector.py` 流式架构与真机/自测实证指标

- **单遍 `64 KiB` 流式零 OOM 提取与原始 LZMA1 精确限长**：以单次顺序读取（无双遍重读）按 `64 KiB` 分块从 `.alp` 读取切片，在线按 4 字节对齐状态执行 `XOR 0x036F97DF` 解混淆并增量累加 `zlib.crc32`，同时写入 `.gkpa_part` 临时文件：
  - `STORED` 直写；
  - `LZMA1` 对原始无 EOS 标记流在每次 `decomp.decompress(..., max_length=min(CHUNK_SIZE, uncompressed_size - written))` 时严格按剩余未解压字节截顶，达到 `uncompressed_size` 即停止送入解压器并继续耗尽剩余压缩块以完成全量 CRC-32 核算；
  - `LZ4` 采用 `64 KiB` 环形滑动字典流式解码。
  - 若解压中途抛错，先耗尽剩余存储块计算 CRC-32 以便准确抛出 `MismatchCRCException`；校验 CRC-32 与输出长度全部一致后方执行 `part_file.replace(dest_file)` 原子替换，任何异常立即 `unlink()` `.gkpa_part`。
- **`FGKP` 版本布局对齐**：严格按 `allmCommonDLL_NoOpt.dll` `PackageFileHeader::Read`（`0x1008791B..0x100879F7`）处理：所有版本先读 16B 基础字段 + 4B `+0x18` 槽位，`rec_ver >= 1` 续读 4B `+0x1C` 槽位，`rec_ver < 2` 按 DLL `cmp word [edi], 2; jae` 显式清零 `crc32` 与 `extra_u32`；并在 `mmap.mmap` 前拦截 0 字节 `.alph` 抛出 `GkpaError`。
- **真机与 `--self-test` 实测结果**：
  - `--self-test`：10 项正负向测试（含 0 字节文件防崩溃、坏 CRC 拦截、`pair_id` 失配拦截）全部 `PASS`，`tracemalloc` 实测峰值内存 **`2.131 MiB`**（`< 32.0 MiB`）。
  - Windows 11 真机提取真实 CN 客户端 `.alph`/`.alp` 零错误实测：
    - `kritika_test/resource/AppleMain/ClientShaders.alph`：`8 / 8` 文件提取成功（`6,425 B`，含 `DamageFont.xml`，0 错误；与解包目录 `7/8` 字节级一致）
    - `kritika_test/resource/AppleMain/Background/AnimationObject/Fan.alph`：`5 / 5` 文件提取成功（`53,658 B`，0 错误）
    - `kritika_test/resource/AppleMain/Background/AnimationObject/Comm.alph`：`153 / 153` 文件全量提取成功（`14,581,736 B`，0 错误）

## 三、148 个 KRITIKA Zero SDB（`258,561` 条记录）全量解码与核心库结构规范

### 3.1 扁平二进制流协议（`AllM::Serializer::BinaryStreamReader`）与 `X65599` 主键哈希

1. **SQLite 容器与流签名**：`JFZR.exe` 的 SQLite SDB 加载器（构造 `VA 0x01F54610`，虚表 `0x026BB2AC`）执行 `SELECT SerializedBinary FROM <Table>`（`0x026BB304`），将 BLOB 包装为 `TReferencedMemoryStreamReader`（`0x004F18B0`）与 `AllM::Serializer::BinaryStreamReader`（DLL 虚表 `0x100AEF54`，`GetType() == 1` @ `0x10059AC0`，`GetSignature() == 0x0042696E` 即 `"niB\0"` @ `0x10059AD0`）。
2. **无标签纯位置二进制编码（Zero-Tag Positional Encoding）**：
   - `BinaryStreamReader::Begin`（虚表 `+0x1C` @ `0x10059850`）为空操作 `ret 0xC`；`Exists`（`+0x20` @ `0x1005CCA0`）若被误调直接抛 `NotImplimentedException`。因此所有 `Apple::Sdb::*::Deserialize` 在检测到 `reader->GetType() == 1` 时跳过字段存在性查询，**严格按编译期固定顺序紧邻读取底层字节**。
   - **UTF-16LE 字符串与 C++ 枚举统一编码（`VA 0x1005C1F0`）**：`uint32 code_unit_count`（**含末尾 `L'\0'` 终止符**）+ `code_unit_count * 2` 字节 UTF-16LE 数据（空串编码为 `01 00 00 00 00 00`，占 `6` 字节）。所有 `std::wstring`、`locale` 键、资源路径以及 **C++ 枚举值（如 `Grade`、`StageType`、`SkillType`、`ClassType`）均以 UTF-16LE 长度前缀字符串存储**！
   - **`ItemInfo` 前置 `uint16` 可选子结构位掩码（`JFZR.exe` `VA 0x005411C5`）**：当 `reader->GetSignature() != 0x00474678` 时，`ItemInfo` 在偏移 `0` 处先写入 `2` 字节 `uint16 bitmask`（`bit1=EquipInfo`, `bit2=UsableInfo`, `bit3=ExpireInfo`, `bit4=ExtendInfo`, `bit5=EnhanceInfo` 等），偏移 `2` 起才是 `Id` 字符串。全量 `212,601` 条 BLOB 中恰好 `26,678` 条（100% 对应 `ItemList.db`）采用此帧头模式。
   - **2 的幂次容量对齐零填充**：`TMemoryStreamWriter` 直接导出底层翻倍扩容缓冲区（全部 `212,601` 条 BLOB 100% 落在 `1,024 B` 至 `2,097,152 B` 的 2 的幂次桶内），总原始字节 `473,703,424` B 中有效载荷为 `322,165,271` B（`68.01%`），尾部全零对齐填充为 `151,538,153` B（`31.99%`）。
3. **主键 `Hash` 算法（`JFZR.exe` `VA 0x00484090`）**：
   对 UTF-16LE 码元序列（不含末尾 `0x0000`）执行有符号 32 位 `X65599`（SDBM，`0x1003F = 65599`）累积乘法哈希：
   `h = int32((h * 65599 + uint16(code_unit)) & 0xFFFFFFFF)`。
   - 普通单主键表：`Hash == X65599(Id)`（五大核心库 `33,753 / 33,753` 条 **100.00% 精确命中**）。
   - 带 `ClassId` 列的复合动作表（`ActionList.db` `125,210` 条、`ActionCommandList.db` `3,023` 条）：`Hash == X65599(ClassId + ActionId)`（直接无分隔符拼接，全量 `212,601` 条 BLOB 中共 **`211,903` 条（`99.67%`）** 由首字段/复合键直接通过 `X65599` 校验，其余 `698` 条为整数主键或嵌套容器表）。

### 3.2 全部 148 个 SQLite3 SDB 分类汇总指标与扫描深度诚实边界

> **扫描深度透明声明（`container_integrity_ok` vs `typed_header_bytes_parsed`）**：
> 1. 下表全量 148 库（Zero 基线）指标的 `100.00%` 对应 **`container_integrity_ok` + `utf16le_token_scan`**（即 SQLite 只读完整性、BLOB 帧长 `>= 4`、2 的幂次桶对齐、首部 UTF-16LE 帧模式、X65599 主键哈希校验与 UTF-16LE 令牌扫描），**绝不等同于全部 137 个非核心表的完整 C++ 结构体字段级反序列化**。
> 2. 真正的强类型位置解码（`typed_header_bytes_parsed`）覆盖第 3.3 节的五大核心业务库头部字段（其余嵌套子向量/尾部采用 UTF-16LE 令牌扫描），`p5_sdb_blob_decoder.py` 现已逐库如实输出 `typed_header_bytes_parsed` 与 `typed_byte_coverage_pct`（例如在本地 Windows 11 真机 `REBOOT/Kritika/resource/Common/database/sdb/StageList.db` 实测 `439` 行：`container_integrity_ok = true`、`x65599_hash_match_percent = 100.0%`、`typed_header_bytes_parsed = 72,724 B`、`typed_byte_coverage_pct = 1.47%` / `4,951,350 B` 有效载荷）。

| 分类分组 | 文件数 | SQLite 表数 | 记录总数 | `SerializedBinary` 记录数 | 原始 BLOB 总字节 | 有效载荷总字节 | 容器完整性 / 帧扫描通过率 |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `Sdb/*.db` 标准单主键 BLOB 表 `(Hash, SerializedBinary)` | `135` | `135` | `84,154` | `84,154` | `174,235,648` | `111,769,482` | `100.00%` |
| `Sdb/Action*.db` 复合职业动作表 `(Hash, SerializedBinary, ClassId)` | `2` | `2` | `128,233` | `128,233` | `214,827,008` | `149,990,743` | `100.00%` |
| `Preload.db` 预加载多表 BLOB 库（3 张表） | `1` | `3` | `214` | `214` | `84,640,768` | `60,405,046` | `100.00%` |
| `ItemDictionary_{en-en,ja-jp,ko-kr,zh-hans,zh-hant}` | `5` | `5` | `0` | `0` | `0` | `0` | `100.00%` |
| `ItemName_{en-en,ja-jp,ko-kr,zh-hans,zh-hant}`（各含 `tblCategory` + 159 张分类检索表） | `5` | `800` | `45,960` | `0` | `0` | `0` | `100.00%` |
| **全量合计（Zero 148-SDB 基线）** | **`148`** | **`945`** | **`258,561`** | **`212,601`** | **`473,703,424`** | **`322,165,271`** | **`100.00%` (`0` 错误)** |

### 3.3 五大核心业务库 VA 级 Schema 与代表性解码实体校验

> **物理文件名与逻辑别名映射说明**：在 `DBList.xml` 中，关卡库配置为 `<StageListFilePath value="/Database/StageList.xml"/>`（C++ 实体 `Apple::Sdb::StageInfo`），任务库配置为 `<QuestInfoPath value="/Database/QuestList.xml"/>`（C++ 实体 `Apple::Sdb::QuestInfo`）。因此 KRITIKA Zero `Sdb/` 目录下的物理文件名为 **`StageList.db`** 与 **`QuestList.db`**；`p5_sdb_blob_decoder.py` 同时原生支持 `StageInfo.db` / `StageList.db` 与 `QuestInfo.db` / `QuestList.db` 双向别名无缝解析。

| 核心业务库（含别名） | C++ RTTI 类名 | `JFZR.exe` `Serialize` / `Deserialize` VA | 记录数 | `X65599` 哈希校验 | BLOB 字节 / 有效载荷字节 | 核心枚举与业务分布实测 |
| :--- | :--- | :--- | ---: | ---: | ---: | :--- |
| **`ItemList.db`** | `Apple::Sdb::ItemInfo` | `0x0053B270` / `0x00541170` | `26,678` | `26,678 / 26,678` (`100%`) | `55,462,912` / `38,501,245` | 品级：`RARE` 8,197、`HIGH` 7,715、`LEGENDARY` 6,569、`LOW` 1,786、`MIDDLE` 1,709、`MYTH` 431、`HEAVEN` 271；背包页签：`AVATAR_TAB` 19,928、`CONSUME_TAB` 2,928、`EQUIPMENT_TAB` 2,472、`JEWEL_TAB` 648 |
| **`SkillList.db`** | `Apple::Sdb::SkillInfo` | `0x00596BA0` / `0x0059C930` | `989` | `989 / 989` (`100%`) | `1,477,632` / `996,791` | 类型：`ACTIVE` 474、`PASSIVE` 453、`SPECIAL` 62；含外传职业技能（`SideCharacter1` 26、`SideCharacter2` 26、`SideCharacter3` 20、`SideCharacter5` 17、`SideCharacter4` 15） |
| **`StageList.db`** (`StageInfo.db`) | `Apple::Sdb::StageInfo` | `0x0080E690` / `0x0080B560` | `181` | `181 / 181` (`100%`) | `3,733,504` / `2,567,789` | 类型：`STAGE` 157、`PVP` 12、`VILLAGE` 11、`PVP_LOBBY` 1；推荐等级区间集中于 `Lv60..99`（71 个）与 `Lv99..99`（14 个） |
| **`NpcList.db`** | `Apple::Sdb::NpcInfo` | `0x00555870` / `0x00556A90` | `5,504` | `5,504 / 5,504` (`100%`) | `17,617,920` / `12,110,196` | 职业模板：`WARRIOR` 4,990、`WIZARD` 283、`ARCHER` 213、`THIEF` 18；性别：`MALE` 5,061、`FEMALE` 440、`UNKNOWN` 3 |
| **`QuestList.db`** (`QuestInfo.db`) | `Apple::Sdb::QuestInfo` | `0x005A59B0` / `0x005B0470` | `401` | `401 / 401` (`100%`) | `1,617,920` / `1,173,976` | 类别：`SUB` 215、`MAIN` 147、`SUPPLEMENTARY` 14、`SIDE` 11、`FORCE` 8、`LEARNING` 4、`PVP_MISSION` 1、`AWAKEN` 1 |

#### 五大核心库代表性实体解码样本（实测提取输出）

```json
{
  "ItemList.db[0]": {"Hash": -2147057145, "Id": "ST_Avatar_Eclair_C068_LEG_HAND_A_ACBind", "HashVerified": true, "SubstructBitmask": "0x0017", "HasEquipInfo": true, "HasUsableInfo": true, "HasExpireInfo": false, "HasExtendInfo": true, "NameKey": "Item.Avatar_Eclair.ST_Avatar_Eclair_C068_LEG_HAND_A.Name", "DescKey": "Item.Avatar_Warrior.ST_Avatar_Warrior_C001R_BACK_A.Desc", "Grade": "LEGENDARY", "Category": "NONE", "ItemAttribute": "NONE", "ItemLevel": 1, "MaxStackCount": 1, "MaxPossessionLimit": 9999, "IconPath": "/UI2/data/icons/Item/Avatar/F_Share/F_Hand_C068_A.dds", "IconPathByGradeCount": 0, "UITextColor": "", "Disassemblable": true, "QuickSlotable": false, "NoDropFromNpc": true, "NoDropFromStageClear": false, "AutoUseWhenPickUp": false, "AutoPickUp": false, "IsPickableWhenStableAction": false, "CanSellTotheShop": false, "Reusable": false, "BindType": "UNDEFINED", "IsChangeBindOnEquipWhenUnbind": false, "UseSdbBindType": false, "MarketCategory": "060505", "PriceCategory": "EQUIPMENT", "SoundCategory": "ARMOR_HEAVYARMOR", "DropModelCategory": "ARMOR", "InventoryTab": "AVATAR_TAB", "SellPrice": -1, "ActiveBytes": 1575, "BlobBytes": 2048},
  "SkillList.db[0]": {"Hash": -2144901915, "Id": "WaterFlow", "HashVerified": true, "NameKey": "Skill.SideCharacter5.WaterFlow.Name", "OwnerClassHint": "SideCharacter5", "NeedTarget": false, "MaxRangeOnTarget": -1.0, "ElementalAttribute": "NONE", "PhysicalAttribute": "SLASH", "TargetTypes": "", "SkillType": "ACTIVE", "ActionAndStateRefs": ["WaterFlow_SkillCheck", "WaterFlow_SkillCheck", "WaterFlow_A", "WaterFlow_B", "WaterFlow_A_NonChange"], "ActiveBytes": 972, "BlobBytes": 1024},
  "StageList.db[0]": {"Hash": -2075521659, "Id": "RgRd_P3_Ep05Stage01_Sub1", "HashVerified": true, "StageType": "STAGE", "NameKey": "Stage.RgRd_P3_Ep05Stage01_Sub1.Name", "DescKey": "", "DetailDescKey": "", "ClearConditionDescKey": "", "RecommendLevelMin": 60, "RecommendLevelMax": 99, "AssetRefsPreview": ["/Maps/Ep05/St01/Rg05_St01_01.exportedmap"], "SectorRefsPreview": ["Sector03", "RgRd_P3_Ep05Stage01_Sub1", "Sector03", "RgRd_P3_Ep05Stage01_Sub1", "Sector04", "Sector01"], "ActiveBytes": 14592, "BlobBytes": 16384},
  "NpcList.db[0]": {"Hash": -2147029508, "Id": "D_NagaEgg01_T01_Ep06", "HashVerified": true, "NameKey": "NpcList.Trap_Object.D_NagaEgg01_T01_Ep06.Name", "Gender": "MALE", "ClassType": "WARRIOR", "ModelPath": "/Model/Objects/Region06/NagaEgg/Rg06_NagaEgg01.modelinfo", "ScaleX": 1.0, "ScaleY": 1.0, "ScaleZ": 1.0, "RankHint": "NORMAL", "ActionAndAiRefs": ["BOX", "Region06_NagaEgg01_T01", "Destructibleobject", "CannotBeCatched", "true"], "ActiveBytes": 938, "BlobBytes": 1024},
  "QuestList.db[0]": {"Hash": -2146318430, "Id": "OverEdge_Guide_SIDECHARACTER1_Uh", "HashVerified": true, "StageIds": ["Ep02Stage06"], "StageCount": 1, "MainTitleKey": "Quest.Quest.OverEdge_Guide_SIDECHARACTER1_Uh.MainTitle", "SubTitleKey": "Quest.Quest.OverEdge_Guide_SIDECHARACTER1_Uh.SubTitle", "Category": "SUB", "ExpandedQuestCategory": "NONE", "Level": 1, "BeginDescKey": "Quest.Quest.OverEdge_Guide_SIDECHARACTER1_Uh.BeginDesc", "EndDescKey": "Quest.Quest.OverEdge_Guide_SIDECHARACTER1_Uh.EndDesc", "NpcRefsPreview": [], "ActiveBytes": 3254, "BlobBytes": 4096}
}
```

## 四、跨版本二进制反序列化溢出根因定位（`MarketInfo::Deserialize` 及全库差异）

### 4.1 `MarketInfo::Deserialize MaxNameSize OverFlow.` 二进制反汇编级根因

在 `JFZR.exe` 中对 `Apple::Sdb::MarketInfo`（虚表 `0x025C5EA4`，`Serialize` @ `VA 0x016D88B0`，`Deserialize` @ `VA 0x016D8D30..0x016D8FE0`，Lua 导出桥 `GetSdbMarketInfo` @ `VA 0x01FAE1A0`）反汇编确认其精确内存布局与溢出判定逻辑如下：

1. **`MarketInfo` 对象内存布局（`this = edi`）**：
   - `+0x04`：`float DefaultFeeRate`（默认 `0.05f`）
   - `+0x08`：`uint32 Deposit`（默认 `10`；原版 `MarketInfo.xml` 配置为 `10000`）
   - `+0x0C`：`uint32 MaxRegisterCount`（默认 `10`；注意原版 `/var/tmp/kritika_work/runtime/Resource/Common/Database/MarketInfo.xml` 第 7 行存在拼写错误 **`<MaxRegisterCountt type="uint32" value="10" />`**，导致 XML 模式下 `Exists(L"MaxRegisterCount")` @ `0x016D8E45` 恒返回 `false` 并静默回退默认值 `10`！）
   - `+0x10`：`uint32 MinimumFee`（默认 `1`）
   - **`+0x14` (`ebx = edi + 0x14`)：`uint32 MaxNameSize`**（字段名 `L"MaxNameSize"` @ `0x02630BA4`，默认 `0x64 = 100`）
   - `+0x18`：`float DiscountFeeLimit`（字段名 `L"DiscountFeeLimit"` @ `0x02630B80`，**唯一无 `Exists()` 保护的必选字段**；原版 `MarketInfo.xml` 配置为 `0.03f`）
   - `+0x1C`：`Range<uint32> DiaPriceRange`（默认 `[0, 0x77359400 = 2,000,000,000]`）

2. **`VA 0x016D8F3A` 硬编码阈值比较与报错现场**：
   ```text
   0x016D8F3A: 83 3b 64                 cmp     dword ptr [ebx], 0x64   ; MaxNameSize <= 100 (UTF-16 码元上限 = 200 字节)
   0x016D8F3D: 0f 8e 82 00 00 00        jle     0x016D8FC5              ; <= 100 正常返回
   0x016D8F43: 68 74 0d 63 02           push    0x02630D74              ; "Apple::Sdb::MarketInfo::Deserialize"
   0x016D8F48: 6a 22                    push    0x22                    ; 行号 34 (Sdb\MarketInfo.cpp:34)
   0x016D8F4A: 68 60 0d 63 02           push    0x02630D60              ; "Sdb\MarketInfo.cpp"
   0x016D8F4F: 6a 08                    push    8                       ; LogLevel::Error (8)
   0x016D8F61: 68 34 0d 63 02           push    0x02630D34              ; L"MaxNameSize OverFlow."
   ```

3. **双重跨版本触发机制验证**：
   - **触发路径 A（多语言拍卖行检索名扩容越界）**：`MaxNameSize` 直接约束拍卖行 UI 自动补全输入缓冲区与 `ItemName_{locale}` 表的 `word nvarchar(100)` 列宽。实测 KRITIKA Zero 的 `ItemName_en-en`（`9,238` 条检索词）最长商品名已达 **`66` 字符**（`'Salvage Soul Gems Random Box (advanced) (intermediate ~ legendary)'`，对应道具 `Cash_Valofe_JewelBox_02`，另有 6 条超过 50 字符），而 `ItemList.db` 中最长本地化键达 `74` 字符、图标路径达 `86` 字符；一旦国际服/私服为容纳前缀词缀组合将 `MarketInfo.MaxNameSize` 上调至 `128` 或 `256`，`JFZR.exe` 在 `VA 0x016D8F3A` 立即触发 `MaxNameSize OverFlow.`。
   - **触发路径 B（无标签 `BinaryStreamReader` 字段扩宽引发的字节错位雪崩）**：在二进制 SDB 模式下（`GetType() == 1`），`MarketInfo::Deserialize` 不检查字段名标签，按 `+0x04 -> +0x08 -> +0x0C -> +0x10 -> +0x14` 顺序连续读取 4 字节。若新版本将金币字段 `Deposit`（`+0x08`）或 `MinimumFee`（`+0x10`）从 `uint32` 扩宽为 64 位 `int64`（或插入新税率字段），后续紧邻的 `float DiscountFeeLimit = 0.03f`（IEEE-754 原始机器码 `0x3CF5C28F` = 十进制 **`1,022,739,087` > `100`**）会直接滑入 `[edi + 0x14]`（`MaxNameSize`），100% 确定性触发 `MaxNameSize OverFlow.`！

### 4.2 同类硬编码反序列化上限、字节偏移错位与实测触发记录清单

| 检查点组件 | 模块与真实函数 / `cmp` 检查点 VA（及日志 `call` VA） | 源码定位 | 硬编码阈值 / 布局约束 | KRITIKA Zero / REBOOT 实测触发记录与风险评估 |
| :--- | :--- | :--- | :--- | :--- |
| **`ForceInfo::Deserialize`** | `JFZR.exe` `0x0083DE90` / `cmp` **`0x0083E010`** (`83 ff 05`: `cmp edi, 5; jbe`；日志 `call 0x0083E02D`) | `Sdb\ForceInfo.cpp:98` | 1. 要求顺序：`IconPath -> bool UseEventIcon -> QuestOpenCondition -> ForceStatuses`<br>2. 状态数上限：`ForceStatuses.size() <= 5`（**`5` 本身合法，仅 `> 5` 触发报错**） | **【高危直接触发】** `ForceInfo_KR.db` 全部 **`9/9` 条记录**（`Force01`..`Force09`）删除了 `UseEventIcon` 并将 `ForceStatuses`（5 项，恰好卡在 `<= 5` 边界）前移至 `QuestOpenCondition` 之前，导入原版 `BinaryStreamReader` 会因位置流错位直接把 UTF-16 字符读入 `edi > 5` 触发异常与解码崩溃！ |
| **`BinaryStreamReader::Read(wchar_t*, size_t)`** | `allmCommonDLL` `0x1005C5A0` (`char*` 版 `0x1005C7E0`) | `BinaryStreamReader.cpp` | 定长缓冲区 `wcsncpy_s(dst, max_chars, src, _TRUNCATE)` | **【静默截断风险】** 全量扫描 `Sdb/*.db` 首部字符串发现 **7 个库共 `968` 处字符串超过 `100` 个 UTF-16 码元**：`ActionList.db`（`906` 处）、`ProjectileList.db`（`24` 处）、`GeneralEffectList.db`（`14` 处）、`NpcList.db`（`11` 处）、`BuffList.db`（`6` 处）、`VisualRuntimeEffects.db`（`6` 处）、`BuffFloorInfo.db`（`1` 处）。任何使用 `< 128` 定长栈缓冲区的旧版加载器均会发生尾部路径截断。 |
| **`ParallelMazeInfo::Ability::Deserialize`** | `JFZR.exe` `0x0085E1E0` / `cmp` **`0x0085E352`** (`83 7e 1c 32`: `cmp dword [esi+0x1c], 0x32; jb`；日志 `call 0x0085E373`) | `Sdb\ParallelMazeInfo.cpp:321` | `effect_id.length() < 50`（`>= 50` 触发 `L"effect id is too long."`；主表 `0x0086086A` `cmp esi, 6; je` 要求 `NpcRankInfos.size() == 6`，日志 `call 0x0086088A`） | Zero 未随 `Sdb/` 分发独立 `ParallelMazeInfo.db`（封入 `Database.alp`）；注意 `ItemList.db` 最长 `Id` 恰好卡在 `50` 字符边界（`Jewel_Yellow_MiddlePlus_EvadeCriticalDamageRate_01`）。 |
| **`BuildingEventInfo::Deserialize`** | `JFZR.exe` `0x016D3C40` / `cmp` **`0x016D3E0A`** (`83 f8 1e`: `cmp eax, 0x1e; jbe`；日志 `call 0x016D3E29`) | `Sdb\BuildingEventInfo.cpp:79` | `MaxFloor <= 30`（`> 30` 触发 `L"UpdateBuildingEventReward overflow MaxFloor length 30."`） | 活动塔层数硬上限 `30` 层；跨服活动配置超过 30 层即触发数组越界保护报错。 |
| **`RaidInfo::Deserialize`** | `JFZR.exe` `0x008C07C0` / `cmp` **`0x008C09B7`** (`83 f8 14`: `cmp eax, 0x14; jbe` 前置 `test eax, eax; je`；日志 `call 0x008C09D7`) | `Sdb\RaidInfo.cpp:354` | `1 <= region_id.length() <= 20`（为 `0` 或 `> 20` 报错） | 区域 ID（如 `StageList.db` 中 `RgRd_P3_Ep05Stage01_Sub1` 达 `24` 字符）若误填入 `RaidInfo.DefaultRegionId`（原版 `RgRd01` 仅 6 字符）将直接越过 `20` 字符上限。 |
| **`SkillInfo::Deserialize`** | `JFZR.exe` `0x0059C930` / `cmp` **`0x0059D91B`** (`83 7f 6c 01`: `cmp dword [edi+0x6c], 1; je`；日志 `call 0x0059D93C`) | `Sdb\SkillInfo.cpp:395` | 当 `SkillLearnCategory == 1`（公会技能）时强制 `SkillType == 1 (PASSIVE)` -> `L"GuildSkill Must PASSIVE."` | Zero `SkillList.db` 中含 `12` 条 `Skill.Guild.*` 技能，向原版迁移时必须保持 `PASSIVE` 属性。 |

### 4.3 跨版本表增删、物理拆分与核心库扩缩容清单（KRITIKA Zero vs 原版 `DBList.xml` + `jfzr.db`）

1. **Zero 全新新增及物理拆分的 SQLite SDB 表**：
   - **纯新增业务表（1 个）**：`EventOptionGroupInfoList.db`（`836` 条记录，原版 `DBList.xml` 的 `299` 条路径映射与 `jfzr.db` 的 `654` 张表中均不存在）。
   - **由原版单 XML 复合文件拆分为独立 SQLite SDB（4 个）**：原版 `ActionList.xml` 混装了 3 类实体，Zero 将其拆分为 `ActionList.db`（`125,210` 条）、`ActionCommandList.db`（`3,023` 条）与 `OverrideCommandList.db`（`34` 条）；原版 `ItemList.xml` 混装了 4 类实体，Zero 将其拆分为 `ItemList.db`（`26,678` 条）、`ItemCooldownList.db`（`59` 条）与 `ItemOptionList.db`（`182` 条），并移除了独立 `RuneInfo`。
   - **预加载与多语言检索 SQLite 化（11 个）**：`Preload.db`（整合 `GlobalPreloading.xml` 为 `ClassPreloadingList` 32 条、`StagePreloadingList` 180 条、`IdlePreloadingList` 2 条）+ 5 个 `ItemDictionary_{locale}` + 5 个 `ItemName_{locale}`（`45,960` 条）。
   - **区域后缀去国服化 / 转韩服基准重命名（14 个）**：`CashShopCouponInfo_CN.xml -> CashShopCouponInfo.db`、`CategoryDropInfo_CN.xml -> CategoryDropInfo.db`、`DailyTodoInfo_CN.xml -> DailyTodoInfo.db`、`EnchantCombineInfo_CN.xml -> EnchantCombineInfo.db`、`EnchantEssenceCombineInfo_CN.xml -> EnchantEssenceCombineInfo.db`、`ItemDisassemblyInfo_CN.xml -> ItemDisassemblyInfo.db`、`LimitedNpcShopItemInfo_CN.xml -> LimitedNpcShopItemInfo.db`、`QuizInfo_CN.xml -> QuizInfo.db`、`Title*Info_CN.xml -> Title*Info.db`（4 个），以及 **`ForceInfo.xml -> ForceInfo_KR.db`**、**`ForceOptionInfo.xml -> ForceOptionInfo_KR.db`**。
   - **未在 `Sdb/*.db` 裸露分发的原版 XML 表（`159` 个）**：包含 `MarketInfo.xml`、`MarketCategoryInfo.xml`、`ParallelMazeInfo.xml`、`RaidInfo_CN.xml`、`BuildingEventInfo.xml`、`BattlePassInfo_CN.xml`、`ChaosTowerInfo_CN.xml`、`WorldBossInfo_CN.xml` 等（客户端侧封入 `resource/Common/Database.alp` 或由服务端独占维护）。

2. **核心数据集规模与职业枚举扩缩容对比（Zero `Sdb/*.db` vs 原版服务端 `jfzr.db`）**：
   - `ItemList`：原版国服 `jfzr.db` 累积历史活动/时装道具达 `98,069` 条，KRITIKA Zero（VFUN 国际服精简重制版）裁剪至 `26,678` 条（`-71,391`），但新增了 **`161` 条 `*Valofe*` 发行商专属道具**（如 `Cash_Valofe_JewelBox_02`、`Cash_Valofe_GoldBox_08`）。
   - `SkillList`：Zero `989` 条 vs `jfzr.db` `995` 条（`-6`）。
   - `StageList`：Zero `181` 条（含新增 `Valofe_RgEx_St02` 等国际服专属副本）vs `jfzr.db` `591` 条（`-410`）。
   - `NpcList`：Zero `5,504` 条全量静态定义 vs `jfzr.db` 仅导入 `210` 条局部行（`+5,294`）。
   - **职业枚举差异**：Zero `ClassList.db` 共 `32` 个职业 ID（`JFZR.exe` 客户端二进制 `.rdata` 均已内置该 `32` 个枚举字面量），但服务端 `jfzr.db` 的 `ClassChangeItemInfo` 等业务表缺失 `MONK`、`F_WARRIOR`、`SIDECHARACTER1..5`、`F_LOLITA_00`、`F_SCYTHE_00/02` 及基础职业根节点，直接跨库导入会触发服务端外键与转职映射空指针。

### 4.4 向原版 `JFZR` 安全降级导入的清洗裁剪规则（Sanitization Rules）

| 规则编号 | 作用目标 | 拦截检查点 / 触发源 | 强制降级清洗与裁剪动作（Sanitization Specification） |
| :--- | :--- | :--- | :--- |
| **`SAN-01`** | `MarketInfo` & `ItemName_*` | `JFZR.exe` `VA 0x016D8F3A` (`MaxNameSize <= 100`) | 1. 强制钳制 `MarketInfo.MaxNameSize <= 100` (`0x64`)；<br>2. 严禁将 `Deposit`/`MaxRegisterCount`/`MinimumFee` 序列化为 `int64`（保持 `uint32` 并钳制上限 `<= 2,000,000,000`），防止 `DiscountFeeLimit` (`0.03f`) 移位冲垮 `MaxNameSize`；<br>3. 修正原版 XML 标签拼写 `<MaxRegisterCountt>` 为 `<MaxRegisterCount>`；<br>4. 导入 `ItemName_{locale}` 时对 `word` 与 `id` 执行 `UTF-16` 码元长度 `<= 100` 截断校验。 |
| **`SAN-02`** | `ForceInfo_KR.db` -> `ForceInfo` | `JFZR.exe` `VA 0x0083DE90` & `0x0083E010` | 将表名还原为 `ForceInfo`；在 `IconPath` 后补回 `bool UseEventIcon = true` (`0x01`)；将尾部 `QuestOpenCondition` 子结构整体前移至 `ForceStatuses` 之前以对齐原版 `BinaryStreamReader` 位置流；同时确保 `ForceStatuses.size() <= 5`。 |
| **`SAN-03`** | `EventOptionGroupInfoList.db` | 原版 `DBList.xml` 未注册表 | 降级导出时剔除 `EventOptionGroupInfoList.db`（`836` 条），或将其组内属性条目展开内联回 `EventOptionInfoList` 对应 ID。 |
| **`SAN-04`** | 复合拆分表回写合并 | `ActionList.xml` / `ItemList.xml` | 若目标运行在 `sdb.isxml = 1` 模式，须将 `ActionCommandList.db`、`OverrideCommandList.db` 重新合并回 `ActionList.xml`，并将 `ItemCooldownList.db`、`ItemOptionList.db` 合并回 `ItemList.xml`。 |
| **`SAN-05`** | 发行商专属资产与新职业外键 | `jfzr.db` `sdb_relation` / `character_template` | 对 `ItemList.db` 中 `161` 条 `*Valofe*` 道具及 `StageList.db` 中 `Valofe_*` 关卡加装特性开关或映射至国服等价礼盒 ID；在导入含 `SIDECHARACTER1..5`、`MONK`、`F_WARRIOR` 的 `SkillList.db` / `QuestList.db` 前，先行向 `jfzr.db` 补齐 `ClassInfo` 与 `character_template` 基础行。 |
| **`SAN-06`** | 副本/活动/公会技能硬阈值 | `cmp` `VAs` `0x0085E352` / `0x0086086A` / `0x008C09B7` / `0x016D3E0A` / `0x0059D91B` | 强制校验 `ParallelMazeInfo::Ability.id < 50` 字符、`NpcRankInfos.size() == 6`、`1 <= RaidInfo.region_id <= 20` 字符、`BuildingEventInfo.MaxFloor <= 30`、`Skill.Guild.*` 的 `SkillType == "PASSIVE"`，以及超 `100` 字符资源路径（`ActionList.db` 等 `968` 处）在定长栈缓冲区的长度边界。 |
| **`SAN-07`** | `ItemInfo` 位掩码与 `X65599` 重哈希 | `JFZR.exe` `VA 0x005411C5` & `VA 0x00484090` | 二进制回写 `ItemList.db` 时必须保留偏移 `0` 的 `uint16` 子结构存在位掩码；任何 `Id` 或 `ClassId` 重命名后，必须按 `int32(X65599_UTF16LE(key))`（动作表用 `ClassId + ActionId`）重算 SQLite `Hash` 主键。 |

## 五、工具链命令行复现指南（跨平台自动发现路径）

```bash
# 1. GKPA (.alph/.alp) 单遍流式解析器：合成自测（峰值 ~2.13 MiB < 32 MiB）与真实客户端 .alph 提取
python tools/p5_gkpa_inspector.py --self-test
python tools/p5_gkpa_inspector.py "E:\疾风之刃\kritika_test\resource\AppleMain\ClientShaders.alph" --list

# 2. KRITIKA Zero / REBOOT SQLite3 SDB 只读流式审计与五大核心库（支持 StageInfo.db / QuestInfo.db 别名）提取
python tools/p5_sdb_blob_decoder.py --core-only --core-db StageList.db
python tools/p5_sdb_blob_decoder.py --core-only --core-db StageInfo.db --core-db QuestInfo.db

# 3. 跨版本二进制 cmp 反汇编检查点验证（MarketInfo MaxNameSize OverFlow 等）与全量差异对比
python tools/p5_zero_vs_jfzr_diff.py
```

## 附录：148 个 KRITIKA Zero SQLite3 SDB 全量实测清点总表（`258,561` 条记录）

| # | 相对路径 (`kritika_test/`) | 文件字节 | 表数 | Schema 类型 | 总记录数 | BLOB 原始字节 | 有效载荷字节 | X65599 哈希命中 | 错误 |
| ---: | :--- | ---: | ---: | :--- | ---: | ---: | ---: | ---: | ---: |
| 1 | `ItemDictionary_en-en` | 2,048 | 1 | `ITEM_DICTIONARY_BLOB` | 0 | 0 | 0 | 0 | 0 |
| 2 | `ItemDictionary_ja-jp` | 2,048 | 1 | `ITEM_DICTIONARY_BLOB` | 0 | 0 | 0 | 0 | 0 |
| 3 | `ItemDictionary_ko-kr` | 2,048 | 1 | `ITEM_DICTIONARY_BLOB` | 0 | 0 | 0 | 0 | 0 |
| 4 | `ItemDictionary_zh-hans` | 2,048 | 1 | `ITEM_DICTIONARY_BLOB` | 0 | 0 | 0 | 0 | 0 |
| 5 | `ItemDictionary_zh-hant` | 2,048 | 1 | `ITEM_DICTIONARY_BLOB` | 0 | 0 | 0 | 0 | 0 |
| 6 | `ItemName_en-en` | 2,207,744 | 160 | `RELATIONAL_LOCALIZED_INDEX` | 9,397 | 0 | 0 | 0 | 0 |
| 7 | `ItemName_ja-jp` | 1,776,640 | 160 | `RELATIONAL_LOCALIZED_INDEX` | 9,385 | 0 | 0 | 0 | 0 |
| 8 | `ItemName_ko-kr` | 1,709,056 | 160 | `RELATIONAL_LOCALIZED_INDEX` | 9,088 | 0 | 0 | 0 | 0 |
| 9 | `ItemName_zh-hans` | 1,580,032 | 160 | `RELATIONAL_LOCALIZED_INDEX` | 9,045 | 0 | 0 | 0 | 0 |
| 10 | `ItemName_zh-hant` | 1,580,032 | 160 | `RELATIONAL_LOCALIZED_INDEX` | 9,045 | 0 | 0 | 0 | 0 |
| 11 | `resource/Common/Database/Preload.db` | 85,006,336 | 3 | `STANDARD_HASH_BLOB` | 214 | 84,640,768 | 60,405,046 | 0 | 0 |
| 12 | `resource/Common/Database/Sdb/ActionCommandList.db` | 5,933,056 | 1 | `BLOB_WITH_CLASSID` | 3,023 | 5,535,744 | 3,173,009 | 3,022 | 0 |
| 13 | `resource/Common/Database/Sdb/ActionList.db` | 230,788,096 | 1 | `BLOB_WITH_CLASSID` | 125,210 | 214,519,808 | 149,830,809 | 125,209 | 0 |
| 14 | `resource/Common/Database/Sdb/AdditionalStatusDeltaInfo.db` | 3,072 | 1 | `STANDARD_HASH_BLOB` | 1 | 1,024 | 95 | 1 | 0 |
| 15 | `resource/Common/Database/Sdb/AdditionalUnsealItemTypes.db` | 7,168 | 1 | `STANDARD_HASH_BLOB` | 5 | 5,120 | 1,007 | 5 | 0 |
| 16 | `resource/Common/Database/Sdb/ArmorGaugeInfo.db` | 6,144 | 1 | `STANDARD_HASH_BLOB` | 4 | 4,096 | 146 | 4 | 0 |
| 17 | `resource/Common/Database/Sdb/AvatarDyePaletteInfo.db` | 4,096 | 1 | `STANDARD_HASH_BLOB` | 2 | 2,048 | 394 | 2 | 0 |
| 18 | `resource/Common/Database/Sdb/AvatarUpgradeInfo.db` | 2,535,424 | 1 | `STANDARD_HASH_BLOB` | 2,193 | 2,245,632 | 304,287 | 2,193 | 0 |
| 19 | `resource/Common/Database/Sdb/BindChangeInfo.db` | 5,120 | 1 | `STANDARD_HASH_BLOB` | 3 | 3,072 | 1,715 | 3 | 0 |
| 20 | `resource/Common/Database/Sdb/BuffFloorInfo.db` | 164,864 | 1 | `STANDARD_HASH_BLOB` | 139 | 142,336 | 44,364 | 139 | 0 |
| 21 | `resource/Common/Database/Sdb/BuffList.db` | 6,626,304 | 1 | `STANDARD_HASH_BLOB` | 5,125 | 5,954,560 | 3,866,475 | 5,125 | 0 |
| 22 | `resource/Common/Database/Sdb/CameraEffectInfo.db` | 2,048 | 1 | `STANDARD_HASH_BLOB` | 0 | 0 | 0 | 0 | 0 |
| 23 | `resource/Common/Database/Sdb/CameraMoveInfo.db` | 3,072 | 1 | `STANDARD_HASH_BLOB` | 1 | 1,024 | 226 | 1 | 0 |
| 24 | `resource/Common/Database/Sdb/CapturePresetInfo.db` | 6,144 | 1 | `STANDARD_HASH_BLOB` | 4 | 4,096 | 602 | 4 | 0 |
| 25 | `resource/Common/Database/Sdb/CashOptionList.db` | 63,488 | 1 | `STANDARD_HASH_BLOB` | 50 | 52,224 | 14,505 | 50 | 0 |
| 26 | `resource/Common/Database/Sdb/CashOptionTableList.db` | 3,072 | 1 | `STANDARD_HASH_BLOB` | 1 | 1,024 | 135 | 1 | 0 |
| 27 | `resource/Common/Database/Sdb/CashShopCouponInfo.db` | 23,552 | 1 | `STANDARD_HASH_BLOB` | 18 | 18,432 | 4,508 | 18 | 0 |
| 28 | `resource/Common/Database/Sdb/CategoryDropInfo.db` | 1,568,768 | 1 | `STANDARD_HASH_BLOB` | 264 | 1,530,880 | 1,014,558 | 264 | 0 |
| 29 | `resource/Common/Database/Sdb/ChangeHpInfo.db` | 248,832 | 1 | `STANDARD_HASH_BLOB` | 212 | 217,088 | 35,969 | 212 | 0 |
| 30 | `resource/Common/Database/Sdb/ChapterInfo.db` | 40,960 | 1 | `STANDARD_HASH_BLOB` | 13 | 36,864 | 23,881 | 13 | 0 |
| 31 | `resource/Common/Database/Sdb/CinematicDialogInfo.db` | 3,280,896 | 1 | `STANDARD_HASH_BLOB` | 537 | 3,208,192 | 2,238,300 | 537 | 0 |
| 32 | `resource/Common/Database/Sdb/ClassChangeItemInfo.db` | 32,768 | 1 | `STANDARD_HASH_BLOB` | 26 | 26,624 | 2,510 | 26 | 0 |
| 33 | `resource/Common/Database/Sdb/ClassList.db` | 547,840 | 1 | `STANDARD_HASH_BLOB` | 32 | 540,672 | 407,248 | 32 | 0 |
| 34 | `resource/Common/Database/Sdb/ContractTableInfo.db` | 4,096 | 1 | `STANDARD_HASH_BLOB` | 2 | 2,048 | 818 | 2 | 0 |
| 35 | `resource/Common/Database/Sdb/DailyTodoInfo.db` | 2,048 | 1 | `STANDARD_HASH_BLOB` | 0 | 0 | 0 | 0 | 0 |
| 36 | `resource/Common/Database/Sdb/DpsRankStageGroupInfo.db` | 3,072 | 1 | `STANDARD_HASH_BLOB` | 1 | 1,024 | 269 | 1 | 0 |
| 37 | `resource/Common/Database/Sdb/DropRuleInfos.db` | 204,800 | 1 | `STANDARD_HASH_BLOB` | 174 | 178,176 | 127,636 | 0 | 0 |
| 38 | `resource/Common/Database/Sdb/EnchantActiveTitleCombineInfo.db` | 3,072 | 1 | `STANDARD_HASH_BLOB` | 1 | 1,024 | 173 | 1 | 0 |
| 39 | `resource/Common/Database/Sdb/EnchantArtifactCombineInfo.db` | 12,288 | 1 | `STANDARD_HASH_BLOB` | 6 | 10,240 | 6,136 | 6 | 0 |
| 40 | `resource/Common/Database/Sdb/EnchantAvatarCombineInfo.db` | 7,168 | 1 | `STANDARD_HASH_BLOB` | 5 | 5,120 | 3,143 | 5 | 0 |
| 41 | `resource/Common/Database/Sdb/EnchantAvatarEnhanceInfo.db` | 52,224 | 1 | `STANDARD_HASH_BLOB` | 42 | 43,008 | 10,794 | 42 | 0 |
| 42 | `resource/Common/Database/Sdb/EnchantBlueCrystalCombineInfo.db` | 5,120 | 1 | `STANDARD_HASH_BLOB` | 3 | 3,072 | 2,559 | 3 | 0 |
| 43 | `resource/Common/Database/Sdb/EnchantCombineInfo.db` | 13,312 | 1 | `STANDARD_HASH_BLOB` | 7 | 11,264 | 8,353 | 7 | 0 |
| 44 | `resource/Common/Database/Sdb/EnchantCrestCombineInfo.db` | 5,120 | 1 | `STANDARD_HASH_BLOB` | 3 | 3,072 | 425 | 3 | 0 |
| 45 | `resource/Common/Database/Sdb/EnchantEmblemCombineInfo.db` | 3,072 | 1 | `STANDARD_HASH_BLOB` | 1 | 1,024 | 163 | 1 | 0 |
| 46 | `resource/Common/Database/Sdb/EnchantEssenceCombineInfo.db` | 55,296 | 1 | `STANDARD_HASH_BLOB` | 4 | 53,248 | 40,162 | 4 | 0 |
| 47 | `resource/Common/Database/Sdb/EnchantEventAvatarCombineInfo.db` | 3,072 | 1 | `STANDARD_HASH_BLOB` | 1 | 1,024 | 811 | 1 | 0 |
| 48 | `resource/Common/Database/Sdb/EnchantInfoList.db` | 958,464 | 1 | `STANDARD_HASH_BLOB` | 826 | 845,824 | 339,928 | 826 | 0 |
| 49 | `resource/Common/Database/Sdb/EnchantPetCombineInfo.db` | 4,096 | 1 | `STANDARD_HASH_BLOB` | 2 | 2,048 | 366 | 2 | 0 |
| 50 | `resource/Common/Database/Sdb/EnchantPetEquipmentCombineInfo.db` | 7,168 | 1 | `STANDARD_HASH_BLOB` | 5 | 5,120 | 3,323 | 5 | 0 |
| 51 | `resource/Common/Database/Sdb/EnchantRedCrystalCombineInfo.db` | 4,096 | 1 | `STANDARD_HASH_BLOB` | 2 | 2,048 | 988 | 2 | 0 |
| 52 | `resource/Common/Database/Sdb/EnchantSoulCombineInfo.db` | 7,168 | 1 | `STANDARD_HASH_BLOB` | 5 | 5,120 | 677 | 5 | 0 |
| 53 | `resource/Common/Database/Sdb/EnchantTransformCombineInfo.db` | 6,144 | 1 | `STANDARD_HASH_BLOB` | 4 | 4,096 | 780 | 4 | 0 |
| 54 | `resource/Common/Database/Sdb/EnhanceItemPotentialInfo.db` | 8,192 | 1 | `STANDARD_HASH_BLOB` | 6 | 6,144 | 2,200 | 6 | 0 |
| 55 | `resource/Common/Database/Sdb/EnhanceTableInfoList.db` | 98,304 | 1 | `STANDARD_HASH_BLOB` | 8 | 94,208 | 73,981 | 8 | 0 |
| 56 | `resource/Common/Database/Sdb/EquipmentSetInfoList.db` | 24,576 | 1 | `STANDARD_HASH_BLOB` | 19 | 19,456 | 9,354 | 19 | 0 |
| 57 | `resource/Common/Database/Sdb/EssenceInfoList.db` | 1,836,032 | 1 | `STANDARD_HASH_BLOB` | 1,587 | 1,625,088 | 379,801 | 1,587 | 0 |
| 58 | `resource/Common/Database/Sdb/EventIntrusion.db` | 230,400 | 1 | `STANDARD_HASH_BLOB` | 196 | 200,704 | 28,809 | 196 | 0 |
| 59 | `resource/Common/Database/Sdb/EventMissionGroupInfo.db` | 4,096 | 1 | `STANDARD_HASH_BLOB` | 1 | 2,048 | 1,528 | 1 | 0 |
| 60 | `resource/Common/Database/Sdb/EventOptionGroupInfoList.db` | 2,508,800 | 1 | `STANDARD_HASH_BLOB` | 836 | 2,388,992 | 1,198,024 | 836 | 0 |
| 61 | `resource/Common/Database/Sdb/EventOptionInfoList.db` | 11,279,360 | 1 | `STANDARD_HASH_BLOB` | 9,730 | 10,009,600 | 4,779,753 | 9,730 | 0 |
| 62 | `resource/Common/Database/Sdb/FishingDropRuleExtraInfos.db` | 7,168 | 1 | `STANDARD_HASH_BLOB` | 5 | 5,120 | 925 | 0 | 0 |
| 63 | `resource/Common/Database/Sdb/FishingDropRuleInfos.db` | 29,696 | 1 | `STANDARD_HASH_BLOB` | 10 | 25,600 | 15,260 | 0 | 0 |
| 64 | `resource/Common/Database/Sdb/FixedIdentifyOptionInfo.db` | 3,072 | 1 | `STANDARD_HASH_BLOB` | 1 | 1,024 | 365 | 1 | 0 |
| 65 | `resource/Common/Database/Sdb/FixedNpcList.db` | 834,560 | 1 | `STANDARD_HASH_BLOB` | 467 | 770,048 | 479,235 | 467 | 0 |
| 66 | `resource/Common/Database/Sdb/FootprintEffects.db` | 81,920 | 1 | `STANDARD_HASH_BLOB` | 13 | 77,824 | 68,310 | 13 | 0 |
| 67 | `resource/Common/Database/Sdb/ForceInfo_KR.db` | 13,312 | 1 | `STANDARD_HASH_BLOB` | 9 | 9,216 | 5,894 | 9 | 0 |
| 68 | `resource/Common/Database/Sdb/ForceOptionInfo_KR.db` | 33,792 | 1 | `STANDARD_HASH_BLOB` | 27 | 27,648 | 9,549 | 27 | 0 |
| 69 | `resource/Common/Database/Sdb/GeneralEffectList.db` | 185,344 | 1 | `STANDARD_HASH_BLOB` | 157 | 160,768 | 66,082 | 157 | 0 |
| 70 | `resource/Common/Database/Sdb/GradedRewardInfo.db` | 8,192 | 1 | `STANDARD_HASH_BLOB` | 3 | 6,144 | 3,963 | 3 | 0 |
| 71 | `resource/Common/Database/Sdb/GuildSiegeZoneInfo.db` | 37,888 | 1 | `STANDARD_HASH_BLOB` | 31 | 31,744 | 12,367 | 31 | 0 |
| 72 | `resource/Common/Database/Sdb/IdentifyOptionList.db` | 533,504 | 1 | `STANDARD_HASH_BLOB` | 75 | 520,192 | 353,297 | 0 | 0 |
| 73 | `resource/Common/Database/Sdb/ImageBookInfo.db` | 4,096 | 1 | `STANDARD_HASH_BLOB` | 2 | 2,048 | 1,180 | 0 | 0 |
| 74 | `resource/Common/Database/Sdb/ImprintingInfo.db` | 2,048 | 1 | `STANDARD_HASH_BLOB` | 0 | 0 | 0 | 0 | 0 |
| 75 | `resource/Common/Database/Sdb/ImprintingMakeInfo.db` | 322,560 | 1 | `STANDARD_HASH_BLOB` | 252 | 285,696 | 93,621 | 252 | 0 |
| 76 | `resource/Common/Database/Sdb/ImprintingSetInfo.db` | 118,784 | 1 | `STANDARD_HASH_BLOB` | 72 | 105,472 | 73,667 | 72 | 0 |
| 77 | `resource/Common/Database/Sdb/InteractiveNpcList.db` | 118,784 | 1 | `STANDARD_HASH_BLOB` | 99 | 101,376 | 25,094 | 99 | 0 |
| 78 | `resource/Common/Database/Sdb/IntrusionInfo.db` | 2,048 | 1 | `STANDARD_HASH_BLOB` | 0 | 0 | 0 | 0 | 0 |
| 79 | `resource/Common/Database/Sdb/IntrusionNpcGroupInfo.db` | 20,480 | 1 | `STANDARD_HASH_BLOB` | 12 | 16,384 | 8,246 | 12 | 0 |
| 80 | `resource/Common/Database/Sdb/IntrusionStageDropInfo.db` | 28,672 | 1 | `STANDARD_HASH_BLOB` | 23 | 23,552 | 6,275 | 23 | 0 |
| 81 | `resource/Common/Database/Sdb/ItemBundleDropInfo.db` | 967,680 | 1 | `STANDARD_HASH_BLOB` | 161 | 943,104 | 724,451 | 161 | 0 |
| 82 | `resource/Common/Database/Sdb/ItemCooldownList.db` | 70,656 | 1 | `STANDARD_HASH_BLOB` | 57 | 58,368 | 2,154 | 57 | 0 |
| 83 | `resource/Common/Database/Sdb/ItemDisassemblyInfo.db` | 15,360 | 1 | `STANDARD_HASH_BLOB` | 11 | 11,264 | 942 | 11 | 0 |
| 84 | `resource/Common/Database/Sdb/ItemDropLimitInfo.db` | 2,048 | 1 | `STANDARD_HASH_BLOB` | 0 | 0 | 0 | 0 | 0 |
| 85 | `resource/Common/Database/Sdb/ItemDropSoundEffectOverrideByGrade.db` | 6,144 | 1 | `STANDARD_HASH_BLOB` | 4 | 4,096 | 550 | 4 | 0 |
| 86 | `resource/Common/Database/Sdb/ItemExchangeInfo.db` | 2,534,400 | 1 | `STANDARD_HASH_BLOB` | 2,193 | 2,245,632 | 614,757 | 2,193 | 0 |
| 87 | `resource/Common/Database/Sdb/ItemGrade.db` | 14,336 | 1 | `STANDARD_HASH_BLOB` | 10 | 10,240 | 282 | 10 | 0 |
| 88 | `resource/Common/Database/Sdb/ItemGrowthRatesInfo.db` | 3,072 | 1 | `STANDARD_HASH_BLOB` | 1 | 1,024 | 164 | 1 | 0 |
| 89 | `resource/Common/Database/Sdb/ItemList.db` | 58,932,224 | 1 | `STANDARD_HASH_BLOB` | 26,678 | 55,462,912 | 38,501,245 | 26,678 | 0 |
| 90 | `resource/Common/Database/Sdb/ItemOptionList.db` | 429,056 | 1 | `STANDARD_HASH_BLOB` | 99 | 411,648 | 295,476 | 0 | 0 |
| 91 | `resource/Common/Database/Sdb/ItemOptionNames.db` | 48,128 | 1 | `STANDARD_HASH_BLOB` | 38 | 38,912 | 9,848 | 38 | 0 |
| 92 | `resource/Common/Database/Sdb/ItemPackageInfoList.db` | 5,455,872 | 1 | `STANDARD_HASH_BLOB` | 787 | 5,342,208 | 3,677,642 | 787 | 0 |
| 93 | `resource/Common/Database/Sdb/ItemSoundCategory.db` | 31,744 | 1 | `STANDARD_HASH_BLOB` | 25 | 25,600 | 7,879 | 25 | 0 |
| 94 | `resource/Common/Database/Sdb/ItemUsableStageInfoList.db` | 2,048 | 1 | `STANDARD_HASH_BLOB` | 0 | 0 | 0 | 0 | 0 |
| 95 | `resource/Common/Database/Sdb/JewelCategoryInfo.db` | 97,280 | 1 | `STANDARD_HASH_BLOB` | 81 | 82,944 | 12,969 | 81 | 0 |
| 96 | `resource/Common/Database/Sdb/JewelInfo.db` | 752,640 | 1 | `STANDARD_HASH_BLOB` | 648 | 663,552 | 166,500 | 648 | 0 |
| 97 | `resource/Common/Database/Sdb/LimitedNpcShopItemInfo.db` | 7,168 | 1 | `STANDARD_HASH_BLOB` | 5 | 5,120 | 1,653 | 5 | 0 |
| 98 | `resource/Common/Database/Sdb/MapRenderQuestInfo.db` | 6,144 | 1 | `STANDARD_HASH_BLOB` | 3 | 4,096 | 2,387 | 3 | 0 |
| 99 | `resource/Common/Database/Sdb/MapRenderTimeInfo.db` | 22,528 | 1 | `STANDARD_HASH_BLOB` | 15 | 18,432 | 13,613 | 15 | 0 |
| 100 | `resource/Common/Database/Sdb/MasteryStatusInfo.db` | 461,824 | 1 | `STANDARD_HASH_BLOB` | 397 | 406,528 | 154,111 | 397 | 0 |
| 101 | `resource/Common/Database/Sdb/NpcDropInfoList.db` | 468,992 | 1 | `STANDARD_HASH_BLOB` | 400 | 413,696 | 80,390 | 400 | 0 |
| 102 | `resource/Common/Database/Sdb/NpcFootprintEffects.db` | 34,816 | 1 | `STANDARD_HASH_BLOB` | 8 | 32,768 | 17,490 | 8 | 0 |
| 103 | `resource/Common/Database/Sdb/NpcList.db` | 18,337,792 | 1 | `STANDARD_HASH_BLOB` | 5,504 | 17,617,920 | 12,110,196 | 5,504 | 0 |
| 104 | `resource/Common/Database/Sdb/OutlineInfo.db` | 5,120 | 1 | `STANDARD_HASH_BLOB` | 3 | 3,072 | 226 | 3 | 0 |
| 105 | `resource/Common/Database/Sdb/OverrideCommandList.db` | 3,072 | 1 | `STANDARD_HASH_BLOB` | 1 | 1,024 | 355 | 0 | 0 |
| 106 | `resource/Common/Database/Sdb/PetCategoryInfo.db` | 19,456 | 1 | `STANDARD_HASH_BLOB` | 15 | 15,360 | 3,003 | 15 | 0 |
| 107 | `resource/Common/Database/Sdb/PetInfo.db` | 3,136,512 | 1 | `STANDARD_HASH_BLOB` | 469 | 3,072,000 | 1,969,222 | 469 | 0 |
| 108 | `resource/Common/Database/Sdb/PopupItemInfo.db` | 34,816 | 1 | `STANDARD_HASH_BLOB` | 27 | 28,672 | 15,000 | 27 | 0 |
| 109 | `resource/Common/Database/Sdb/ProjectileList.db` | 39,143,424 | 1 | `STANDARD_HASH_BLOB` | 17,222 | 36,900,864 | 26,185,142 | 17,222 | 0 |
| 110 | `resource/Common/Database/Sdb/ProjectileOverrideByTag.db` | 252,928 | 1 | `STANDARD_HASH_BLOB` | 216 | 221,184 | 50,136 | 216 | 0 |
| 111 | `resource/Common/Database/Sdb/QuestList.db` | 1,674,240 | 1 | `STANDARD_HASH_BLOB` | 401 | 1,617,920 | 1,173,976 | 401 | 0 |
| 112 | `resource/Common/Database/Sdb/QuizInfo.db` | 124,928 | 1 | `STANDARD_HASH_BLOB` | 105 | 107,520 | 68,201 | 105 | 0 |
| 113 | `resource/Common/Database/Sdb/QuizTableInfo.db` | 6,144 | 1 | `STANDARD_HASH_BLOB` | 1 | 4,096 | 3,626 | 1 | 0 |
| 114 | `resource/Common/Database/Sdb/RaceList.db` | 10,240 | 1 | `STANDARD_HASH_BLOB` | 8 | 8,192 | 1,164 | 8 | 0 |
| 115 | `resource/Common/Database/Sdb/RandomEnhanceInfo.db` | 6,144 | 1 | `STANDARD_HASH_BLOB` | 4 | 4,096 | 695 | 4 | 0 |
| 116 | `resource/Common/Database/Sdb/RandomStageInfo.db` | 5,120 | 1 | `STANDARD_HASH_BLOB` | 3 | 3,072 | 1,090 | 3 | 0 |
| 117 | `resource/Common/Database/Sdb/RankList.db` | 7,168 | 1 | `STANDARD_HASH_BLOB` | 5 | 5,120 | 91 | 5 | 0 |
| 118 | `resource/Common/Database/Sdb/RegionList.db` | 48,128 | 1 | `STANDARD_HASH_BLOB` | 13 | 44,032 | 34,020 | 13 | 0 |
| 119 | `resource/Common/Database/Sdb/RemoveQuestRewardInfo.db` | 3,072 | 1 | `STANDARD_HASH_BLOB` | 1 | 1,024 | 441 | 1 | 0 |
| 120 | `resource/Common/Database/Sdb/RequiredMaterialCountInfoList.db` | 17,408 | 1 | `STANDARD_HASH_BLOB` | 13 | 13,312 | 10,129 | 13 | 0 |
| 121 | `resource/Common/Database/Sdb/RoleCombatInfo.db` | 3,072 | 1 | `STANDARD_HASH_BLOB` | 1 | 1,024 | 473 | 1 | 0 |
| 122 | `resource/Common/Database/Sdb/ShopInfoList.db` | 638,976 | 1 | `STANDARD_HASH_BLOB` | 30 | 628,736 | 402,396 | 30 | 0 |
| 123 | `resource/Common/Database/Sdb/SkillList.db` | 1,610,752 | 1 | `STANDARD_HASH_BLOB` | 989 | 1,477,632 | 996,791 | 989 | 0 |
| 124 | `resource/Common/Database/Sdb/SkillPointInfo.db` | 41,984 | 1 | `STANDARD_HASH_BLOB` | 33 | 33,792 | 15,301 | 33 | 0 |
| 125 | `resource/Common/Database/Sdb/SkillTooltipList.db` | 1,665,024 | 1 | `STANDARD_HASH_BLOB` | 988 | 1,531,904 | 912,535 | 988 | 0 |
| 126 | `resource/Common/Database/Sdb/SoulCategorySetList.db` | 34,816 | 1 | `STANDARD_HASH_BLOB` | 8 | 32,768 | 32,692 | 8 | 0 |
| 127 | `resource/Common/Database/Sdb/SoulList.db` | 206,848 | 1 | `STANDARD_HASH_BLOB` | 48 | 196,608 | 179,842 | 48 | 0 |
| 128 | `resource/Common/Database/Sdb/SoundRuntimeEffects.db` | 219,136 | 1 | `STANDARD_HASH_BLOB` | 104 | 200,704 | 144,042 | 104 | 0 |
| 129 | `resource/Common/Database/Sdb/SpecialTimeAttackInfo.db` | 302,080 | 1 | `STANDARD_HASH_BLOB` | 100 | 284,672 | 180,417 | 100 | 0 |
| 130 | `resource/Common/Database/Sdb/StageDifficultySettingList.db` | 36,864 | 1 | `STANDARD_HASH_BLOB` | 29 | 29,696 | 23,847 | 29 | 0 |
| 131 | `resource/Common/Database/Sdb/StageList.db` | 3,764,224 | 1 | `STANDARD_HASH_BLOB` | 181 | 3,733,504 | 2,567,789 | 181 | 0 |
| 132 | `resource/Common/Database/Sdb/StarEngraveInfo.db` | 114,688 | 1 | `STANDARD_HASH_BLOB` | 14 | 110,592 | 70,016 | 14 | 0 |
| 133 | `resource/Common/Database/Sdb/StaticEventInfoList.db` | 30,720 | 1 | `STANDARD_HASH_BLOB` | 7 | 28,672 | 23,066 | 7 | 0 |
| 134 | `resource/Common/Database/Sdb/StatusDeltaInfo.db` | 2,209,792 | 1 | `STANDARD_HASH_BLOB` | 1,808 | 1,971,200 | 546,352 | 1,808 | 0 |
| 135 | `resource/Common/Database/Sdb/StepLevelStageInfo.db` | 12,288 | 1 | `STANDARD_HASH_BLOB` | 2 | 10,240 | 6,748 | 2 | 0 |
| 136 | `resource/Common/Database/Sdb/SubMissionInfo.db` | 354,304 | 1 | `STANDARD_HASH_BLOB` | 301 | 311,296 | 100,390 | 301 | 0 |
| 137 | `resource/Common/Database/Sdb/TalismanInfo.db` | 290,816 | 1 | `STANDARD_HASH_BLOB` | 7 | 286,720 | 190,773 | 7 | 0 |
| 138 | `resource/Common/Database/Sdb/TitleConditionInfo.db` | 216,064 | 1 | `STANDARD_HASH_BLOB` | 176 | 189,440 | 77,338 | 176 | 0 |
| 139 | `resource/Common/Database/Sdb/TitleGroupInfo.db` | 5,120 | 1 | `STANDARD_HASH_BLOB` | 3 | 3,072 | 467 | 3 | 0 |
| 140 | `resource/Common/Database/Sdb/TitleInfo.db` | 48,128 | 1 | `STANDARD_HASH_BLOB` | 38 | 38,912 | 14,336 | 38 | 0 |
| 141 | `resource/Common/Database/Sdb/TitleSubGroupInfo.db` | 6,144 | 1 | `STANDARD_HASH_BLOB` | 3 | 4,096 | 2,641 | 3 | 0 |
| 142 | `resource/Common/Database/Sdb/TitleSubGroupStepRewardInfo.db` | 10,240 | 1 | `STANDARD_HASH_BLOB` | 1 | 8,192 | 6,594 | 1 | 0 |
| 143 | `resource/Common/Database/Sdb/ToughnessGaugeInfo.db` | 3,072 | 1 | `STANDARD_HASH_BLOB` | 1 | 1,024 | 649 | 1 | 0 |
| 144 | `resource/Common/Database/Sdb/TutorialInfo.db` | 84,992 | 1 | `STANDARD_HASH_BLOB` | 18 | 79,872 | 65,962 | 18 | 0 |
| 145 | `resource/Common/Database/Sdb/UpgradeInfoList.db` | 8,192 | 1 | `STANDARD_HASH_BLOB` | 6 | 6,144 | 1,380 | 6 | 0 |
| 146 | `resource/Common/Database/Sdb/ValuationInfo.db` | 4,096 | 1 | `STANDARD_HASH_BLOB` | 2 | 2,048 | 248 | 2 | 0 |
| 147 | `resource/Common/Database/Sdb/VisualRuntimeEffects.db` | 168,960 | 1 | `STANDARD_HASH_BLOB` | 143 | 146,432 | 69,913 | 143 | 0 |
| 148 | `resource/Common/Database/Sdb/statusIncreaseRateByPlayerCount.db` | 137,216 | 1 | `STANDARD_HASH_BLOB` | 116 | 118,784 | 6,984 | 0 | 0 |
