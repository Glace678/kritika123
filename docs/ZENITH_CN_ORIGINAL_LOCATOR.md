# Phase 14：国服缺失资源本机只读定位

请从含本工具的客户端仓根目录，在 Windows PowerShell 运行。若安装位置不同，只改数据库目录这一项。

    py -3 .\tools\find_zenith_cn_settlement.py 'E:\疾风之刃\Resource\Common\Database' --phase14-original-data

工具只读你明确指定的松散 XML，不扫描其他盘、不解包、不读存档、不上传文件。可以把 JSON
中新增的 phase14_original_data 对象提供给项目维护者；不用提供游戏二进制或玩家数据库。

- category 指向 Item/CategoryDropInfo_CN.xml，存在时列出相对路径、字节数与 SHA-256，
  并说明本地 DBList.xml 是否声明该路径。
- item_ids 只核对 Lv.75 成长任务的三个确切奖励 ID。仅索引本地清单启用的 Item/ 或
  Quest/ 下松散文件中的直接 Apple::ItemInfo ID。任务奖励、强化材料和文本引用都不算定义。
- declared_unverified 是找到一条声明，不代表通过真实性或开服验证；发现重复会单列。
  not_found_in_scanned_files 表示有清单文件未能读取，不能断言其他资料都没有该物品定义。
- 可按 unscanned 的相对路径检查已核对的本机资料是否完整。不需要为本工具切换版本、
  启动游戏或解包；也不要以其他版本文件、空表或同名文本代替。
- 不加选项时，原七份结算 XML 的固定清单摘要、输出和退出状态不变。
  加选项也不会改变原验收退出码，新增状态请读 JSON。

当前授权 Linux 松散资料的实测：清单启用 76 个物品文件，读到 44 个，32 个文件缺失；
三个 ID 未出现在已扫描声明中，CategoryDropInfo_CN.xml 被清单启用但本地缺失。
这些是当前资料的结果，不是对机主 Windows 目录的结论。
