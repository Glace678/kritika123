# 【模块职责】在脚本旁的隔离模拟区回滚单个工具目录。不操作正式游戏。
# 【上游入口与下游输出】显式传入演练编号及批准的清单摘要；返回逐字节校验结果。
# 【线程模型与不变量】共享实现串行锁定；禁止覆盖、删除、触碰存档与原始资源。
# 【安全修改指南（供人类与轻量 AI 阅读）】仅供全新本地演练，不读包中的脚本。
[CmdletBinding()]
param(
    [string]$Rehearsal,
    [string]$ManifestSha256,
    [string]$OverlaySha256Path = '',
    [string]$OverlayRootDir = '',
    [switch]$CheckExtraOverlayFiles,
    [switch]$Idempotent
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

if (![string]::IsNullOrWhiteSpace($OverlaySha256Path)) {
    $verifier = Join-Path -Path $PSScriptRoot -ChildPath 'L154_verify_overlay_sha256.ps1'
    if (!(Test-Path -LiteralPath $verifier -PathType Leaf)) {
        throw 'Missing L154_verify_overlay_sha256.ps1.'
    }
    $verifyArgs = @{ ManifestPath = $OverlaySha256Path }
    if (![string]::IsNullOrWhiteSpace($OverlayRootDir)) {
        $verifyArgs['RootDir'] = $OverlayRootDir
    }
    if ($CheckExtraOverlayFiles) {
        $verifyArgs['CheckExtraFiles'] = $true
    }
    $verifyOutput = & $verifier @verifyArgs
    $exitVar = Get-Variable -Name LASTEXITCODE -ErrorAction SilentlyContinue
    if ($null -ne $exitVar -and $exitVar.Value -ne 0) {
        throw ('Overlay SHA-256 verification failed: ' + ($verifyOutput -join ' '))
    }
}

$helper = Join-Path -Path $PSScriptRoot -ChildPath 'zenith-rehearsal.ps1'
$rehearsalArgs = @{
    Operation = 'Rollback'
    Rehearsal = $Rehearsal
    ManifestSha256 = $ManifestSha256
}
if ($Idempotent) {
    $rehearsalArgs['Idempotent'] = $true
}
& $helper @rehearsalArgs
