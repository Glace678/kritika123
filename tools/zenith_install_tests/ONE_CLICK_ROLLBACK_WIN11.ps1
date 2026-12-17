# 【模块职责】在脚本旁的隔离模拟区回滚单个工具目录。不操作正式游戏。
# 【上游入口与下游输出】显式传入演练编号及批准的清单摘要；返回逐字节校验结果。
# 【线程模型与不变量】共享实现串行锁定；禁止覆盖、删除、触碰存档与原始资源。
# 【安全修改指南（供人类与轻量 AI 阅读）】仅供全新本地演练，不读包中的脚本。
[CmdletBinding()]
param([string]$Rehearsal, [string]$ManifestSha256)
$ErrorActionPreference = 'Stop'
$helper = Join-Path $PSScriptRoot 'zenith-rehearsal.ps1'
& $helper -Operation Rollback -Rehearsal $Rehearsal -ManifestSha256 $ManifestSha256
