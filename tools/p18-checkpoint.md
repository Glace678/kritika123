# Phase 18 双仓检查点

客户端特性分支：`feat/p18-aether-immersion-client`。它与服务端
`feat/p18-aether-immersion-server` 一起构成一份可恢复的检查点。不要推送默认分支。

两仓作为工作目录的 `client/`、`server/` 同级目录摆放。提交前仅暂存已检查的项目源码；不要把凭据、游戏原包、账号数据、工具链或工作目录整体加入提交。
原始资源仍在原资产目录。确认提交后执行服务端仓库内的 `tools/p18_halfhour_backup_daemon.py`：

- 已配置终端认证时：`python3 server/tools/p18_halfhour_backup_daemon.py run --workspace . --remote gdrive`；`watch` 每 20 分钟运行。定时以成功回读时间而非程序启动计。
- 托管连接器模式：先用连接器将两条指定分支推进到已审查的提交，在本地快进到同一 SHA；运行 `prepare`。按返回清单上传快照与状态，并将每份远端完整字节重新计算 SHA-256；仅匹配时调用 `finish --archive-digest … --manifest-digest …`。中断后再次 `prepare` 返回同一不可变快照。不要同时启用两种调度。
- 恢复：在空目录里克隆两个精确基线，验证压缩包的 SHA-256 后解包；分别在对应仓中验证包内的 `server.bundle` / `client.bundle`，从 bundle 引用检出该特性分支，在基线上快进。若某仓未增长则无对应 bundle。最后确认两仓 HEAD 都与清单一致。不要覆盖含未保存改动的工作目录。
