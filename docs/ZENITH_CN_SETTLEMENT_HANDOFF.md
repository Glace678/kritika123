# Windows 11：核对已导出的七份国服结算 XML

在 Windows PowerShell 5.1 中，从客户端源码目录运行（电脑需已有 Python 3.10+）：

```powershell
py -3 -B .\tools\find_zenith_cn_settlement.py 'E:\Export\Resource\Common\Database'
$LASTEXITCODE
```

请用所有者已有的明文导出目录替换示例路径；如果手中只有原始打包资源，本工具不会解包、读取账号或联网。
本工具只读 `DropRuleInfos.xml` 及其固定 SHA-256 对应的七个 CN 结算条目，仅输出相对路径、大小、SHA-256 和状态。
它不读账号或玩家数据库，不复制或上传原件。若只需汇报结果，可复制 JSON，不必发送原始 XML。

- **0**：清单版本匹配，七个相对路径均有可读文件。七个文件内容仍未和权威原件对账；不代表可开服。
- **2**：目录、清单不可读或版本不符。不会回退到其他地区清单或猜测文件位置。
- **3**：清单匹配，但至少一份文件缺失、不可读或是链接等被拒路径。

交接后再用服务端 `tools/zenith_settlement_source_audit.py --require-complete`（输入权威 XML 树和已有静态
`DropRuleInfos.db`）复核规则覆盖。另由隔离空库正常启动并实际跑副本结算，二者都不能用本机文件名或哈希替代。

规则文件按块计算指纹，单文件上限为 96 MiB；不修改原件。
服务端覆盖审计会区分全量清单内的冲突、空键和实际结算引用，不会把未覆盖项计为通过。
七个路径就绪仅解开结算导入。完整起服还要求 `DBList.xml` 指定的 `Item/CategoryDropInfo_CN.xml`；
没有同版本明文时，不可改用其他地区或空表。如果要补这份，只提供该路径的原始 XML，切勿附存档。

### 独立核对：原生类别库不能替代当前国服 XML

原版 `CategoryDropInfo.db` 通过只读 SQLite 完整性检查，264 个原生 ID
全部按本库哈希确认，不是库名识别错误。但依照现行 `DBList.xml` 的
两个怪物掉落组和已授权九份结算规则，实际有 20,134 次语法引用、
1,570 个不同类别 ID，和这份原生类别库的精确文本交集为 **0**。
该计数包括配置引用，不是实机可达数。

因此仍需同版本的 `Resource/Common/Database/Item/CategoryDropInfo_CN.xml`
或能逐字段证明等价的完整国服数据。不能用空表、另一地域的条目或只保留
类别名来启动后宣称掉落一致。无需交付真实角色库或整包商业资源。
