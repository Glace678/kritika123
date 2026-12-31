# Zenith 旁路部署评审候选（尚非安装产品）

`zenith-sidecar.ps1` 提供 Install、Rollback 两个入口。实际激活被显式拒绝；
仅带 `-SyntheticOnly` 并匹配脚本旁新建夹具的私有授权标记时允许操作。
包和目标是独立目录，包只读；目标根下的暂存、不可变世代和指针使用同一父目录，
不触碰旁路外内容。清单以带外 SHA-256 核准，逐成员比对尺寸、散列与精确路径；
不调用包中的程序，不在脚本内下载，不写原版客户端或存档。

本次命令仅运行合成测试。需要 Linux、Python 3.11+、PowerShell 7 和一个空白专用目录：

```sh
cd tools/zenith_install_tests
mkdir scratch
python3 test_zenith_sidecar.py scratch
```

中断测试只终止测试启动的子进程。切换前终止保留当前指针，重复安装会重新核验
已暂存世代再切换；回滚先重新核验两个世代，切换后保留旧资源和状态备份。
原子发布仅指本机同父目录的替换语义，仍需在目标 Windows 同卷和断电环境中实测。
不自动清理保留物；此版本只支持一步回滚。脚本外部必须提供专用、无竞争写入的
合成环境；普通路径检查不等于抵抗具备同账户写权限的并发路径替换。
本结果不替代真实启动入口、签名信任链、Windows 11 / PowerShell 5.1、在用游戏资源、
原版 22 项、真实存档或正式铁锁 10 验收。

## 新的单目录移动演练

使用 `test_zenith_rehearsal.py` 而不是直接对游戏安装目录执行脚本。
在客户端仓库根运行。PROFILES 为服务端生成的 285 行强化配置；OUT 是不存在的新目录。
命令仅创建独立测试树。在 Windows 11 用 `--engine powershell`；Linux 的 `pwsh` 结果单列。

```sh
python3 -B tools/zenith_install_tests/test_zenith_rehearsal.py \
    --engine pwsh --profiles "$PROFILES" --output "$OUT"
```

- 两个 `ONE_CLICK_*_WIN11.ps1` 入口只接受同级新建的 `simulation-<32位编号>` 演练树，
  共享 `zenith-rehearsal.ps1`。不接受外部游戏路径；它们不是成品安装器。
- 校验带外清单摘要、成员散列与长度、相对路径及目标未占用后，将同一卷内的
  `ZenithTools` 从暂存位置移入 `isolated-game`。不覆盖原件，不执行包内脚本。
  Python 测试在核实全部字节后，单独调用安装后的自有强化计算工具并复核整个输出摘要。
- 回滚反向移走工具目录；从启动独立回滚进程之前计时，直至完整演练树目录与文件重新读取完毕。
  三轮的 `rollback_to_verified_ns` 必须分别小于 1,000,000,000。超时也保存 `verification.json`。
- 负对照包括错误清单摘要、空回滚、文件改动、重复安装、额外文件。失败应保护原布局。
  如移动后的校验失败，保留两侧供核实；不要用清理脚本强制覆盖或丢掉失败记录。

此处为单发行目录、无并发外部写入的模拟，不注册启动项、不激活正式游戏。
真实原版 22 项、资源树与存档零漂移另按服务端 `server-source/docs/ZENITH_REHEARSAL.md` 复核。

## L154 `overlay.sha256` 全链路校验与故障注入套件

在严守并发写入锁的前提下，本目录新增以下加固与验收能力：

- `L154_verify_overlay_sha256.ps1`（兼容 Windows PowerShell 5.1 与 PowerShell 7）：逐行校验 `overlay.sha256` 的路径规范（禁止 `..` 穿越与重解析点）、重复条目及逐文件 SHA-256，支持 `-CheckExtraFiles` 检测未登记文件，并输出机器可读 JSON 摘要。
- `ONE_CLICK_INSTALL_WIN11.ps1` / `ONE_CLICK_ROLLBACK_WIN11.ps1`：已启用 `Set-StrictMode -Version Latest`，支持可选 `-OverlaySha256Path`（及 `-OverlayRootDir`、`-CheckExtraOverlayFiles`）在演练前执行全量清单校验，并支持可选 `-Idempotent` 幂等模式（默认保持 `test_zenith_rehearsal.py` 负对照契约）。
- `zenith-rehearsal.ps1`：新增隔离目录内只读属性预检清理（`Clear-ReadOnlyTree`）、`-Idempotent` 幂等判断及移动后校验失败自动移回原位（支持 `-SimulatePostMoveFailure` 故障注入演练）。
- `L154_test_win11_deploy_suite.py`：在临时隔离沙盒中执行 124/124 全量校验、1 字节篡改拦截、缺失/额外/穿越路径拦截、含空格路径、只读文件锁、重复安装/回滚幂等与移动后校验失败自动回退测试，并断言逐文件 SHA-256 差集为 0。

```sh
pwsh -NoProfile -NonInteractive -File tools/zenith_install_tests/L154_verify_overlay_sha256.ps1
python3 -B tools/zenith_install_tests/L154_test_win11_deploy_suite.py --engine pwsh
```

> **锁外后续项说明**：根目录 `apply-to-local.ps1`、`rollback-local.ps1`、`tools/overlay-common.ps1` 与 `tools/WIN11_ONECLICK_VERIFY.ps1` 位于 L154 并发写入锁之外，本次未作修改。建议对应锁持有者在后续独立 PR 中：
> 1. 为 `tools/overlay-common.ps1` 的 `Install-Bytes` 及 `rollback-local.ps1` 增加只读属性清理（仅限受管目标文件），避免只读文件触发 `UnauthorizedAccessException`；
> 2. 为 `apply-to-local.ps1` 增加拷贝中途失败时的自动回滚分支；
> 3. 在 `tools/WIN11_ONECLICK_VERIFY.ps1` 接入 `overlay.sha256` 前置校验。
