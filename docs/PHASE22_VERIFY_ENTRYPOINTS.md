# Phase 22：怎样复核，而不是怎样把结果标绿

用配对的服务端与客户端特性分支。用只读原始目录作为输入，只在另外的专用验证目录写新文件。

## Windows 总入口

```powershell
. D:\AstraTools\env_init.ps1
.\tools\WIN11_ONECLICK_VERIFY.ps1 -Workspace D:\KritikaWork -Catalog D:\KritikaClient_1593\resource\Common\Database
```

`-Quick` 只做构建和基础原生测试。返回 2 表示至少有一项失败、部分完成或未运行；应打开这次新目录的 `verification.json`。历史包、预编产物和试验夹具均不能替代当次门禁。

- 设置窗由新编启动器直接打开。用自造最小 XML 与包含五个合法音量节点的 XML 分开验证保存、重开、取消；两者都不写玩家安装。
- 安装和还原走真实 CMD，只覆盖清单内明确的启动器与设置入口，不是整游戏安装验证。
- 布料的 GNU AVX2 杆求解在普通 Windows 宿主有不稳定情况。Windows 使用同一材料公式的常规杆求解；SSE2 边缘和其他平台已有路径保留。C++ 宿主和 ctypes 宿主独立测同一权威 DLL。
- Edge 使用正常页面、浏览器沙箱和同源 CSP。若要复核最后源帧，应预先提供项目文档指纹一致的公开非战斗步态。检查十秒倒带而非复制一张画面。
- 全目录编译只要有一份失败就不发布不完整覆盖。不要删源项、猜缺省数值或调整游戏技能去凑门槛。

## 经济输入和账本

在客户端运行 `tools/kritika_ctl.py economy-sources --help` 查看同版本价格输入导出参数，再用 `economy-stock-ledger --inputs ... --output ... --days 365` 或 `730`。同名输入、输出不覆盖。实际项目公式由配对服务端工具中的 Lua 5.1 读入，需可用的 Lupa Lua 5.1 后端。

账本守恒检查以每角色、每天为单位；价格要同时看名义篮子、是否成交和连续成交子篮子。全部日账守恒，不等于原游戏经济、实体设备或渲染的全量验证。

## 硬件档一致性

运行 `python tools/test_win22_profile_rates.py` 逐一对比 12 份既有 XML、重新生成的档位及声明的硬件矩阵。7 个旧的后台上限与发货文件不符，现已统一；没有改动发货 XML 或将台式机前台锁帧当作后台值。真实设置窗口可主动选择并保存已有的 20 FPS 上限。

`tools/p9_hardware_matrix_sim.py --output <新文件>` 的 60 个档位都是确定性估算：60/60 匹配，59/60 满足普通估算，54/60 满足高压力假设。它不是 60 块显卡跑分，也不应替代游戏内帧时间。
