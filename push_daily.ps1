$ErrorActionPreference = 'Stop'

$pwshExe = 'C:\Program Files\PowerShell\7\pwsh.exe'
if ($PSVersionTable.PSEdition -ne 'Core') {
    if (-not (Test-Path $pwshExe)) {
        throw '未找到 PowerShell 7，请先安装 pwsh。'
    }

    & $pwshExe -NoProfile -ExecutionPolicy Bypass -File $PSCommandPath
    exit $LASTEXITCODE
}

$utf8NoBom = [System.Text.UTF8Encoding]::new($false)
[Console]::InputEncoding = $utf8NoBom
[Console]::OutputEncoding = $utf8NoBom
$OutputEncoding = $utf8NoBom
$env:PYTHONIOENCODING = 'utf-8'
$env:PYTHONUTF8 = '1'

$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$logDir = Join-Path $scriptDir 'logs'
if (-not (Test-Path $logDir)) {
    New-Item -ItemType Directory -Path $logDir | Out-Null
}

$ts = Get-Date -Format 'yyyyMMdd_HHmmss'
$logFile = Join-Path $logDir "push_daily_$ts.log"
$pyFile = Join-Path $scriptDir 'qq_monitor.py'

$pythonCmd = $null
foreach ($candidate in @('python', 'py')) {
    try {
        $cmd = Get-Command $candidate -ErrorAction Stop
        $pythonCmd = $cmd.Source
        break
    } catch {
    }
}

if (-not $pythonCmd) {
    throw '未找到可用的 Python 解释器。'
}

Write-Host "开始执行每日推送..."
Write-Host "日志文件: $logFile"
Write-Host "执行宿主: PowerShell 7"
Write-Host ""

Write-Host "Python 解释器: $pythonCmd"
Write-Host ""

if ([System.IO.Path]::GetFileName($pythonCmd).Equals('py.exe', [System.StringComparison]::OrdinalIgnoreCase)) {
    & $pythonCmd -3 -X utf8 $pyFile 2>&1 | Tee-Object -FilePath $logFile -Encoding utf8
} else {
    & $pythonCmd -X utf8 $pyFile 2>&1 | Tee-Object -FilePath $logFile -Encoding utf8
}

$exitCode = $LASTEXITCODE
Write-Host ""
if ($exitCode -eq 0) {
    Write-Host "脚本执行结束，退出码: 0"
} else {
    Write-Host "脚本执行失败，退出码: $exitCode"
}

Write-Host "按回车键关闭窗口..."
[void][System.Console]::ReadLine()
exit $exitCode
