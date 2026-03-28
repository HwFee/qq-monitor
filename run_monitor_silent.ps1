$ErrorActionPreference = 'Stop'

$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$logDir = Join-Path $scriptDir 'logs'
if (-not (Test-Path $logDir)) {
    New-Item -ItemType Directory -Path $logDir | Out-Null
}

$ts = Get-Date -Format 'yyyyMMdd_HHmmss'
$logFile = Join-Path $logDir "monitor_$ts.log"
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

if ([System.IO.Path]::GetFileName($pythonCmd).Equals('py.exe', [System.StringComparison]::OrdinalIgnoreCase)) {
    & $pythonCmd -3 $pyFile *> $logFile
} else {
    & $pythonCmd $pyFile *> $logFile
}

exit $LASTEXITCODE
