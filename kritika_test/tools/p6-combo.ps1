# 【模块职责】组合指定 P6 档位的本机覆盖与回滚参数。
# 【上游入口与下游输出】接收 Apply/Rollback 和档位名，定位本仓目录后交给既有 P6 模块。
# 【线程模型与不变量】错误即停止；档位名显式验证，不把预览当真实部署。
# 【安全修改指南（供人类与轻量 AI 阅读）】改组合顺序应先过 PowerShell Parser，再用独立私有目录核验回滚。
[CmdletBinding()]
param([ValidateSet('Apply', 'Rollback')][string]$Action = 'Apply',
[ValidateSet('flagship-144hz-rtx', 'esports-240hz-lowlatency', 'balanced-120hz-physx', 'handheld-60hz-eco')]
[string]$Profile = 'flagship-144hz-rtx')
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$homeDir = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
$root = [IO.Path]::GetFullPath((Join-Path $homeDir '..'))
$tool = Join-Path $root 'client-overlay-repo/tools/p6_combo.py'
if (![IO.File]::Exists($tool)) {
    throw 'Place the reviewed client repository under client-overlay-repo first.'
}
$argsP = @($tool, $Action.ToLowerInvariant(), '--game-root', $root, '--prepared', (Join-Path $homeDir `
    'p6-staged'), '--profile', $Profile)
& python @argsP
if ($LASTEXITCODE -ne 0) {
    throw 'P6 profile transaction did not complete. See the integrity message above.'
}
