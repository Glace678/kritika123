# 【模块职责】在 Windows 11 为本轮重新构建并校验；缺证、失败或部件测试均不冒充全项目通过。
# 【上下游】指定双仓根和只读明文目录。每次向新的 p22-validation/verify-* 写报告。
# 【不变量】不改原版、main、存档或既有输出，不推送，不终止以前的服务器。
# 【复核】默认跑完整 XML 与 Edge，-Quick 只跑本机构建与基础原生门禁；结果必须读 verification.json。
[CmdletBinding()]
param(
    [string]$Workspace = 'D:\KritikaWork',
    [string]$Catalog = 'D:\KritikaClient_1593\resource\Common\Database',
    [string]$PythonPath = '',
    [string]$ScratchRoot = '',
    [switch]$Quick
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
if ([Environment]::OSVersion.Platform -ne [PlatformID]::Win32NT) {
    throw 'Use Windows with the project toolchain.'
}
$init = 'D:\AstraTools\env_init.ps1'
if (Test-Path -LiteralPath $init -PathType Leaf) {
    . $init
}
$validation = Join-Path $Workspace 'p22-validation'
$runner = Join-Path $Workspace 'kritika123\tools\win22_verify.py'
if (-not (Test-Path -LiteralPath $runner -PathType Leaf)) {
    throw 'The Phase 22 client branch and its verification driver are required.'
}
if (-not $PythonPath) {
    $local = Join-Path $validation 'python-tools\Scripts\python.exe'
    if (Test-Path -LiteralPath $local -PathType Leaf) {
        $PythonPath = $local
    } else {
        $PythonPath = (Get-Command python -ErrorAction Stop).Source
    }
}
$stamp = [DateTime]::UtcNow.ToString('yyyyMMddTHHmmssfffZ')
$runId = [Guid]::NewGuid().ToString('N').Substring(0,8)
$tag = 'verify-' + $stamp + '-' + $runId
$output = Join-Path $validation $tag
$flags = @('-X','utf8','-B',$runner,'--workspace',$Workspace,'--catalog',$Catalog)
$flags += @('--output',$output)
if ($ScratchRoot) {
    $flags += @('--scratch-root', $ScratchRoot)
}
if ($Quick) {
    $flags += '--quick'
}
& $PythonPath @flags
$exitCode = $LASTEXITCODE
$receipt = Join-Path $output 'verification.json'
if (Test-Path -LiteralPath $receipt -PathType Leaf) {
    Write-Output ('Verification receipt: ' + $receipt)
} else {
    Write-Output 'No verification receipt was produced.'
}
exit $exitCode
