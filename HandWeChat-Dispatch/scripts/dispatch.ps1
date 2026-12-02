#Requires -Version 5.1
[CmdletBinding()]
param(
    [ValidateSet("start", "stop", "restart", "status")]
    [string]$Action = "start",
    [string]$Config = "config.json"
)

$ErrorActionPreference = "Stop"

$root = Split-Path -Parent $PSScriptRoot
if ([System.IO.Path]::IsPathRooted($Config)) {
    $configPath = $Config
}
else {
    $configPath = Join-Path $root $Config
}

$dataDir = Join-Path $root "data"
$logDir = Join-Path $dataDir "logs"
$pidFile = Join-Path $dataDir "dispatch.pid"
$outLog = Join-Path $logDir "dispatch.out.log"
$errLog = Join-Path $logDir "dispatch.err.log"

New-Item -ItemType Directory -Force -Path $logDir | Out-Null

function Get-RunningProcess {
    if (-not (Test-Path -LiteralPath $pidFile)) {
        return $null
    }
    $saved = Get-Content -LiteralPath $pidFile -ErrorAction SilentlyContinue
    if (-not $saved) {
        return $null
    }
    try {
        return Get-Process -Id ([int]$saved) -ErrorAction SilentlyContinue
    }
    catch {
        return $null
    }
}

function Start-Dispatch {
    $existing = Get-RunningProcess
    if ($existing) {
        Write-Host "dispatch is already running (pid=$($existing.Id))"
        return
    }
    if (-not (Test-Path -LiteralPath $configPath)) {
        throw "config not found: $configPath"
    }

    $python = (Get-Command python -ErrorAction Stop).Source
    $pythonw = Join-Path (Split-Path -Parent $python) "pythonw.exe"
    if (Test-Path -LiteralPath $pythonw) {
        $exe = $pythonw
    }
    else {
        $exe = $python
    }
    $arguments = '-m handwechat_dispatch run --config "' + $configPath + '"'
    $process = Start-Process -FilePath $exe -ArgumentList $arguments `
        -WorkingDirectory $root -WindowStyle Hidden `
        -RedirectStandardOutput $outLog -RedirectStandardError $errLog `
        -PassThru
    Set-Content -LiteralPath $pidFile -Value $process.Id -Encoding ASCII
    Start-Sleep -Milliseconds 1000

    if ($process.HasExited) {
        Remove-Item -LiteralPath $pidFile -ErrorAction SilentlyContinue
        throw "dispatch exited immediately; see $errLog"
    }
    Write-Host "dispatch started (pid=$($process.Id))"
    Write-Host "stdout: $outLog"
    Write-Host "stderr: $errLog"
}

function Stop-Dispatch {
    $existing = Get-RunningProcess
    if (-not $existing) {
        Remove-Item -LiteralPath $pidFile -ErrorAction SilentlyContinue
        Write-Host "dispatch is not running"
        return
    }
    Stop-Process -Id $existing.Id -Force
    Remove-Item -LiteralPath $pidFile -ErrorAction SilentlyContinue
    Write-Host "dispatch stopped (pid=$($existing.Id))"
}

function Show-Status {
    $existing = Get-RunningProcess
    if ($existing) {
        Write-Host "dispatch is running (pid=$($existing.Id))"
    }
    else {
        Write-Host "dispatch is not running"
    }
    if (Test-Path -LiteralPath $errLog) {
        Write-Host "--- last stderr lines ---"
        Get-Content -LiteralPath $errLog -Tail 5
    }
}

switch ($Action) {
    "start" { Start-Dispatch }
    "stop" { Stop-Dispatch }
    "restart" { Stop-Dispatch; Start-Sleep -Milliseconds 300; Start-Dispatch }
    "status" { Show-Status }
}
