# 只读定位普通进图原始 XML

如需复核首章原版教程后半段或 WARRIOR 投射物，请指定已展开的
`Resource/Common/Database`，不需要提供完整游戏包或玩家数据库。

```powershell
py -3 tools/zenith_cn_entry_sources.py 'E:\疾风之刃\Resource\Common\Database'
```

工具只读少量明确路径，输出大小、SHA-256、XML 状态以及实际引用。
现有隔离原树确认了两个未到手的文件：

- `Action/Object/Region01/Tutorial_NpcCheck.xml`。原 ActionList 指向
  此路径；`Tutorial_NpcPopUp01` 的原 NPC 数据使用这个动作列表，
  `Stage01.xml` 存在依赖其销毁状态的原刷怪条件。
- `Projectile/WarriorProjectile.xml`。原 ProjectileList 按
  `/Database/Projectile/WarriorProjectile.xml|WARRIOR` 绑定。

此处路径均相对传入的 Database 目录。工具不进入已压缩的
ALP/ALPH、不改动作或进度、不启动客户端。合法 XML 和备齐引用
只是素材检查，不能证明原版身份、Standby 的下一转移、必然触发
SelfDestroy、攻击命中或后续结算。不要拿其他来源文件同名替代。
