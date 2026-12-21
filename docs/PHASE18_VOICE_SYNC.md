# Phase 18：原声与 12 视位口型，哪些证据成立

## 可用的路径
在客户端仓库用 `python tools/kritika_ctl.py bake-visemes --help` 查看参数。输入是已获使用权的**普通 WAV/Ogg 明文**、明确选定的相对路径与 SHA-256 清单，以及授权小包和该包独立摘要。不会从游戏容器提取，也不修改、合成或重编码原文件。输出独立的 `lips.vsync` 时间轴和 `measurements.json`，不含任何声音。处理者可提供已有的合法、对齐的音素，但必须分开记录声学判断与显式对齐。

```text
python tools/kritika_ctl.py bake-visemes --archive SMALL --expect-archive-sha256 HASH --manifest VOICES.json --expect-manifest-sha256 HASH --output NEW
python model_viewer_upgrade/p9_workshop.py --p18-viseme-preview NEW/lips.vsync PACK_SHA clip-id VOICE_FILE VOICE_SHA
```

清单示例（需替换为所选录音的实际标识和独立摘要；phones 可不填）：
```json
{"schema":"p18-authorized-voices-1","clips":[{"id":"clip-id","file":"line.wav","sha256":"替换为64位摘要","phones":[{"start_ms":0,"end_ms":80,"ipa":"m"}]}]}
```

穹极观察室→「原声口型校时台」只播放选定的一条本机声音。嘴部是工程自有示意图，不是原角色骨骼。起播、暂停、范围寻位、结束以 HTMLAudio 原声音轨时钟驱动，暂停与结束闭口；不通过累加绘制帧推测原声进度。相邻姿态按 35 ms 过渡。HTTP 原样提供选定字节，可单范围读取；修复了缺少范围响应时 Chromium 拖动不能可靠定位的问题。退出房间无需还原声音文件，因为没有改过它们。

## 原表给了什么，没有给什么
从授权小包的原样 DBList 找到唯一 ActionExpressionInfoPath，实际表 4,670 字节，SHA-256 `32d25d17612e61b3309233d2f3143f7b8b5d95fc5307df606101864d370df09c`。九行动作为 Sit_Ready、Anger、Boring、Congratulation、Frustration、Hi、Laugh、Sad、Dance。字段是动作登记，不包含任何嘴骨或音素对照，不拿动作名猜配置。该小包和这两棵 Git 树中未找到按常规扩展名列出的松散录音，这不证明其他合法资源中不存在。没有读受保护的声音容器，未验证任何原游戏录音或原角色绑定。

## 测量方法和实际结果
以 16 kHz 单声道读取合法文件，25 ms 汉明窗、10 ms 步长，计算 13 维 MFCC、LPC-12、能量和周期性。音素不明确会留下低置信度；MBP、TH 等相近姿态不能从此样例证明可自动分辨。12 个工程显示槽为 REST、MBP、FV、TH、TDN、SZ、SHCH、A、E、I、O、U，不宣称与原骨骼一一对应。每条压缩时间轴保留原始 SHA、PCM 样本数、变长帧差、4 位形状和 4 位置信度。

|独立已标元音（无音素提示）|主导输出|匹配|观测 F1/F2 中位数 Hz|
|---|---|---|---|
|i|I|是|242 / 2666|
|u|TDN|否|323 / 752|
|a|TDN|否|1160 / 2683|

**自动分类仅 1/3 命中，不能直接用于整库发布。** 另一方面，另一个独立工程时间夹具是 1.44 秒合成测试音，12 段手工对齐每段 120 ms：12 个姿态按正确顺序和位置读回。这证明时间编码/播放器，不是音素识别 12/12。四条声音 52,725 样本、42 个游程，合成时间轴 330 字节，SHA-256 `f4557b7e447ecf2a38127a42c30e9ef977be1b1ce8bc334e134b8075ece6238c`。原声摘要前后相同，不据此估算 15,000 句能否小于 8 MB。

Chromium 156.0.8078.159 在本地真正播放公开元音 a，元数据 587 ms，ffmpeg 探测 583.75 ms；用键盘在实际滑块定位 50% 读回 293 ms，暂停与原生 ended 后均恢复 REST。ended 时读得浏览器时钟 646 ms，比元数据长 **59 ms**，明确不作为逐帧或亚毫秒准度证明。浏览器续测 5.571 s，不含先前一次声学烘焙。没有物理扬声器/显示器/游戏进程证据、更没有原声三语或全库实测。

## 参照声音署名
元音校准：Denelson83 的 [i：Close front unrounded vowel](https://commons.wikimedia.org/wiki/File:Close_front_unrounded_vowel.ogg)、[u：Close back rounded vowel](https://commons.wikimedia.org/wiki/File:Close_back_rounded_vowel.ogg)、[a：Open front unrounded vowel](https://commons.wikimedia.org/wiki/File:Open_front_unrounded_vowel.ogg)，[CC BY-SA 3.0](https://creativecommons.org/licenses/by-sa/3.0/)。本仓库与恢复包不分发录音；上表是对原样文件的本地测量，嘴图及独立时间夹具为工程自有。
