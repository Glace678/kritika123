# 资源地址核对：完整键域与随机查找是两件事

从客户端仓库根目录执行，只使用自己生成并保存的私有清单，保留输出在仓库之外。
每行 JSON 至少包含虚拟路径 path、归档名 pair、偏移 offset、压缩长度 zsize、展开长度 size。
地址键采用小写相对路径和正斜杠，路径必须属于该归档。无须放入原始 ALP 文件。

```sh
g++ -std=c++20 -O3 kritika_client_toolkit/fast_streaming/chd_oracle.cpp -o "$work/chd_oracle"
python3 -B -m kritika_client_toolkit.fast_streaming.chd_catalog "$work/inventory.jsonl" "$work/index"
python3 -B -m kritika_client_toolkit.fast_streaming.chd_witness --inventory "$work/inventory.jsonl" \
  --folder "$work/index" --oracle "$work/chd_oracle" --output "$work/measured.json"
python3 -B tools/test_zenith_chd_witness.py
```

- 首次建表只接受新的索引目录，核验只写全新的 JSON 报告；只运行本人从源码编译的核验器。
- 归档清单中的同名项合并为一个**拒绝加载**的定位记录，而不是把第一个同名资源当成正确资源。
  其余项也仅可用于定位，不能凭索引推断其内容、编码、校验和和安全可读性。
- Python 同时回读原始清单、归档表、路径表和已写入的磁盘索引。它逐项核实偏移、长度和标志。
  若 N 个唯一名各命中互不重复的槽，且槽总数也是 N，则像集恰有 N 个元素。
  原生进程另以完整路径遍历整张映射，独立维护槽位访问位图，拒绝缺行、异名或重复。
- 通过上面的有限域双射检验不代表无限域没有 64 位指纹碰撞，也不代表已经解码或加速过图。
  位宽统计只描述目录位移元数据，槽另占 32 字节，标准头占 64 字节。
- 原生进程使用三组不同种子，各运行 1,024 批、每批 1,024 次随机读取。保留每批纳秒和 PID。
  canonical_utf8 包含完整规范路径的指纹计算；prehashed 仅反映已缓存指纹的定位成本。
  报告列出每个进程的批均摊耗时中位数，以及三个中位数的最小、中位、最大值。
  使用路径中位数同时报告 40 ns 和 35 ns 标准，退出码以更严格的 35 ns 为准。
  全域正确但超时也写出证据并返回 1，不能拿指纹版本的耗时代替。
