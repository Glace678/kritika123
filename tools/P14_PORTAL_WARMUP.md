# 过门前瞻：从事件到已校验的内存字节

## 如何接入和复核

入口是已有 `python3 -m kritika_client_toolkit preload`。先按原预载流程准备同版 SDB、资产图、
归档索引、角色与静态工作集以及只读 CHD 缓存。门表由服务端仓库的
`tools/zenith_stage_portals.py` 生成，表摘要与资产交接图摘要都必须一致。
`--portal-table`、`--portal-sha256`、`--portal-events` 要么同时提供，要么同时省略。
不要把门表与其他版本的缓存拼接，更不要用表中未解析的资源冒充完整到货。

```sh
python3 tools/test_zenith_portal_chain.py
python3 tools/test_zenith_portal_window.py
python3 tools/zenith_portal_scenarios.py --table "$TABLE" --sha256 "$DIGEST" \
  --exercise Ep06Stage03 --output "$NEW_REPLAY"
python3 -m kritika_client_toolkit preload --sdb "$SDB" --preview-out "$PREVIEW" \
  --handoff "$HANDOFF" --inventory "$INVENTORY" --actors "$ACTORS" --class-xml "$CLASS_XML" \
  --resource "$SOURCE_ROOT" --avatar 2 --cache "$CHD" --exercise Ep06Stage03 \
  --portal-table "$TABLE" --portal-sha256 "$DIGEST" --portal-events "$NEW_REPLAY" \
  --report "$NEW_REPORT"
```

脚本构造的是**合成观察**，不是玩家操作样本。每条有向路线分别跑近门、远处低血量、零先导、
远处未触发四组。近门位置由测试门平移 7 米产生，所以其首选命中不能外推真实预测精度。
远处组在同扇区使用相同观察，不引用实际去向。每组之间清空历史。
实际事件序列每行一个 JSON 对象，先写 `open(stage,sector)`，再依次写
`observe(ms,x,z,hp_fraction)`、`cross(ms,gate,destination,entrance)`。
`ms` 是相对本次入区的非递减毫秒数。`hp_fraction` 指剩余敌方总血量比例，不是玩家血条。

## 五分钟读代码

* `zenith_portal_book.py` 从同版关卡图提取目标扇区的地形、首批角色和已知依赖。
  端点缺失、跨关等排除数不增加预测命中。波次全部就绪、材质全部上传并不在此证明内。
* `zenith_portal_chain.py` 当距离严格小于 18 米或血量严格小于 0.25 时，建立等待、靠近、多个吸收门。
  统一化计算有限时窗的吸收概率，保留未到达概率与泊松尾界。先验只用于排队，不是实测参数。
* `zenith_portal_window.py` 先按概率为候选地形预留，然后按预算填其余条目。
  逻辑净荷上限默认为 64 MiB，可用 `--portal-budget` 指定 1 字节至 256 MiB，最多 4,096 项。
  该上限不包含解释器、压缩块、解码工作内存或系统页缓存；不能据此宣称进程 RSS 不超限。
  两条共享工作线程按队列读取并核对 CRC、尺寸、源版本和 SHA-256。版本变化须重建目录。
* `zenith_portal_trace.py` 只在过门时才取得实际出口。截止时刻取真实读取时间与计划时刻的较早者；
  关窗回收时完成的任务不能补算。缺失、超额、晚到、静态引用未解都保留在结果里。
  输出分列目录初始化、观测排队、消费、摘要、收尾和总交接耗时。关闭窗口回收旧队列可能等待，
  不得用较短的消费耗时代替总耗时。

## 怎样读数字

`terrain_ready` 仅证明地形按时到达；`declared_keys_ready` 需已知初始键全部到达；
`entry_ready` 还要求未解析项为零。`prior_first_choice` 只看首选是否等于真实去向，三者都不是它。
`payload_sha256` 按名字排序依次拼接名字与不可变内容的 SHA-256 再求摘要。
它只覆盖已经交付的字节，不把源目录或未出库的候选资源算在内。
此入口是离线 CLI 与真实缓存读取，不证明游戏已发出事件，不测 GPU 首帧、网络延迟或黑屏时间。
