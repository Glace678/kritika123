# P08｜可增量的明文关卡缓存：分清文件、关卡与地图体

**用途。** 不改原游戏、启动器或其资源归档。把自己已授权的普通 `Database/Stage/**/*.xml`、`DBList.xml`、`StageList.xml` 读入一个全新的私有缓存，再按键逐字节读回或观察已声明的扇区门预读。遇到受保护/非明文资产不处理；图片操作只接受标准颜色 DDS。

```sh
python tools/kritika_ctl.py stage-cache-bake --source ./authorized-plain --cache ./private-stage
python tools/kritika_ctl.py stage-cache-bake --source ./authorized-plain --cache ./private-stage --incremental
python tools/kritika_ctl.py stage-stream inventory --cache ./private-stage
python tools/kritika_ctl.py stage-stream read --cache ./private-stage --key database/stage/bg01/bg01_st04.xml
python tools/kritika_ctl.py stage-stream hint --cache ./private-stage --stage Action01_St01 --sector Sector01 \
  --gate Warp01 --position 82.72 57.41 --velocity 1 0
python tools/kritika_ctl.py color-mip --source ./single-srgb.dds --output ./new-mips.dds \
  --encoder /absolute/build/mip_bake --encoder-sha <local-build-sha256>
```

## 实际有哪些内容

- 只选择了此前获准的小型明文运行资料，未展开 57 个全量分片。Stage 目录 **568 份 XML、42,831,979 字节**，其中 **563** 份根为 `Stage`，另 5 份分别是活动、召唤、练习、2 份难度支撑表。563 份含 563 条定义、**561 个不同 Stage ID**。DBList 直接登记 StageList，后者 **399 个条目**，不能写成 399 个实测可玩地图。
- 原定义列出 1,855 个 sector、2,597 个有坐标的门、1,268 组原始连接；sector 中有 **941 个不同的地图引用字符串**。它们不是已经取得的地图文件。**原地图几何体加载 0 个**，更不是跑完 568 张图，也没有省略关卡/开门条件。
- 连同两份索引，**570 份真正原 XML、42,945,540 字节**与缓存解出数据逐份逐字节一致，路径与各文件摘要的集合指纹 `516794b9a99320efa6ba56a31c6156cce520699c4fab9f4651facc2d7d2af0df`。另外单列 1 个自写 81 字节标记，仅用于检验同长度同时间戳的变更，不属于原版。

## 文件管线及真实性

1. 新增 `p18_stage_bake/store/index`。按正规相对路径列出普通 XML，读取真实大小、mtime(ns)和新算 SHA，绝不只信时间戳。语义索引只取普通 Stage ID、扇区、门和既有引用；原件不改一字。项目专属输出目录、进程写锁、不可变代次和最后原子切换 current，保留上一代。普通读者不写入。
2. 复用已有 CHD 的公开定长槽约定，把带长度、原 SHA 与 CRC32C 的**自有 Zstd 信封**作为已校验的 STORED 容器；不是把 Zstd 冒充旧游戏的 LZ4。已训练 8,192 字节私有 XML 字典。相邻原目录成 41 组，组首对齐 64 KiB；不是把每个小文件浪费为一页。信封负载 2,520,060 B，填充 1,617,184 B，数据页 4,137,244 B；全部代次文件 5,038,338 B，连索引/门表/字典/清单一起约 **8.52:1**。该样本不是用户设想的 1.82 GiB 完整资源库。
3. 首次构建 571 项 2.138 s；完全不变 0.183 s、0 次重编；同大小同 mtime 的独立夹具由 A 改 B 后，**0.295 s 只编 1 个、复用 570 个**。没有改任何实际原件。这里实际环境是温页 Linux 文件系统，不是新购 NVMe 或真实玩家冷启动。
4. 既有原生 CHD 独立读完整 571 个槽。单固定种子的 1,024 批 × 1,024 次查找：**完整规范路径中位 31.564 ns**，预先算好的指纹为 9.383 ns，二者分列。硬件 CRC32C 路径实际为 SSE4.2，标准输入结果 `0xe3069283`。不据此推断百万条其他路径或原游戏首帧。
5. 缓存已在内存的纯 Zstd 解码 **1,050.8 MB/s**，**未达到 1.4 GB/s**。连独立源文件读取、解压、CRC 与 SHA 全部逐项比对耗 0.623 s，两种口径不可混用。原 XML 不删除空白、不改浮点文本，未声称 XML DOM 变快 65%。

## 真实预读与未通过的 Java 用例

私有门表由同一普通资源生成，共 2,526 条有来源/目的标签和来源坐标的建议行。2,511 个可定位来源的目标仍在同一 Stage，一次也没有把“同一 Stage 下一 sector”吹成跨关传送。Python 工坊 CLI 在原门（92.72,57.41）前 10 个**源数据坐标单位**向前，实际读回 92,034 个 XML 字节；在同一点朝反方向、或 30 单位外，均不读。目标地图只报引用，不改权限、不推断碰撞体或角色通过。没有证明这些坐标单位在每张图均等于米。

服务器添加显式摘要的只读 `StagePreloadHintService`，由 `ZenithPillarHub.openStagePreloadHints` 按需打开；未插入任何移动放行分支。727 份生产源码、1,727 个生产类 JDK21 编译通过，用时 16.938 s。首次实际 Java/Python 联合对账因见证的 classpath 缺少原有 SLF4J 依赖失败，正常运行时依赖路径已补到见证，**仍待统一阶段三复跑**；不能将成功的 Python 预读当成 Java 实跑结果。

## 颜色 Mip 及证据归属

普通二维 DX10 显式 sRGB BC1/2/3 或手工确认 sRGB 的同类旧 DDS 可用 `color-mip`。拒绝把未知法线图当颜色、拒绝覆盖已有多层文件与输出，保持原顶层压缩块和 DX10 色彩标记。重用工程既有的线性光 Kaiser 滤波和本机 BC 编码，不新写游戏贴图。BC7 不支持，没有算作通过。

真实外部对照是 [GLI 作者仓库固定提交的 256×256 BC1 sRGB DDS](https://github.com/g-truc/gli/blob/3542f8830178061e0661f5df1e89d36ba7d7b0ab/data/kueken7_rgba_dxt1_srgb.dds)，原完整 9 级、43,852 B，SHA `aa517122736913849acf33f8da64ebe901acad30f87f58f1e243ffe40b319be3`。仅在本机独立复制首层为单级输入，原作者的其余层作为保留对照，绝未声称原件本身缺 Mip。新 9 级至 1×1，32,768 B 顶层块完全相同、DX10 sRGB 标记保留。第一补层对原作者层的 RGBA 8 位 RMS 为 7.79/7.26/7.19/0；最小层 0/4/16/0。**不同滤波器的次级不承诺逐字相同**。成品 SHA `b40dde0618914a5519f441f09548523b9a775fdd249d0ed943eafde068e852f3`。本次未处理原游戏 292 张图，也不分发这张外部作品。

Linux 原生核验器与编码器实跑，Win64/Win32 Mip 工具只交叉编译；该组原生构建 10.447 s，最重并发两工。一次联合冒烟总活跃时间 6.154 s，含继续收集此前未执行的 Python 方向样本，不重复编译或重跑失败的 Java 路径。
