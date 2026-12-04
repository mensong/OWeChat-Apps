#Requires -Version 5.1
<#
  下游应用一键启停（HandWeChat 网关消费方）

  用法：
    apps.bat                   菜单（双击）
    apps.bat start             启动全部
    apps.bat stop              停止全部
    apps.bat restart           重启全部
    apps.bat status            查看本地进程与网关在线状态
    apps.bat start llm-chat    只操作指定应用，多个用逗号分隔
    apps.bat restart llm-chat,monopoly
    apps.bat start database    只启动数据服务
    apps.bat stop database     停止数据服务（停止全部不会停它和记忆服务）
    apps.bat stop memory       停止记忆服务（停止全部不会停它）

  说明：
    - 各应用目录在本脚本同级目录（HandWeChat-Apps）下；license-bot 例外，位于 ..\WindowUse\server。
    - 启动时如果发现同一应用有多个实例，会先全部停掉再启动一个，避免 4009 互踢。
    - license-bot 的网关地址显式指到 $LicenseGateway（脚本原默认指向旧地址）。
    - 启动任一应用前会先确保 HandWeChat-Database 已启动且健康；停止全部不会停数据库。
    - 启动任一应用前会尝试启动 HandWeChat-Memory；停止全部同样不会停它。记忆服务不可用时应用照常运行，只是没有历史上下文。
#>
[CmdletBinding()]
param(
    [string]$Action = "",
    [string[]]$App = @(),
    [string]$GatewayUrl = "http://192.168.228.128:8100",
    [string]$LicenseGateway = "ws://192.168.228.128:8100/api/v1/gateway/ws/app"
)

$ErrorActionPreference = "Stop"
$Root = $PSScriptRoot

function Resolve-Python {
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    return "D:\Users\mensong\AppData\Local\Programs\Python\Python311\python.exe"
}

$PythonGlobal = Resolve-Python

function Get-DatabaseInfo {
    $dir = Join-Path $Root "HandWeChat-Database"
    $address = "127.0.0.1"
    $port = 8101
    $configPath = Join-Path $dir "config.json"
    if (Test-Path -LiteralPath $configPath) {
        try {
            $cfg = Get-Content -LiteralPath $configPath -Raw -Encoding UTF8 | ConvertFrom-Json
            if ($cfg.port) { $port = [int]$cfg.port }
            if ($cfg.host -and $cfg.host -ne "0.0.0.0" -and $cfg.host -ne "::") {
                $address = [string]$cfg.host
            }
        }
        catch {
            Write-Host "  无法解析数据库配置：$configPath，按 127.0.0.1:$port 处理" -ForegroundColor Yellow
        }
    }
    return [pscustomobject]@{
        Dir = $dir
        Address = $address
        Port = $port
        Url = ("http://{0}:{1}" -f $address, $port)
    }
}

function Test-DatabaseHealthy {
    $db = Get-DatabaseInfo
    try {
        $health = Invoke-RestMethod -Uri ("{0}/health" -f $db.Url) -TimeoutSec 2
        return ($health.status -eq "ok")
    }
    catch {
        return $false
    }
}

function Wait-DatabaseHealthy([int]$TimeoutSeconds = 10) {
    $db = Get-DatabaseInfo
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    while ((Get-Date) -lt $deadline) {
        try {
            $health = Invoke-RestMethod -Uri ("{0}/health" -f $db.Url) -TimeoutSec 2
            if ($health.status -eq "ok") {
                Write-Host ("  database：健康（{0}，players={1}）" -f $db.Url, $health.players)
                return $true
            }
        }
        catch { }
        Start-Sleep -Milliseconds 250
    }
    return $false
}

function Get-MemoryInfo {
    $dir = Join-Path $Root "HandWeChat-Memory"
    $address = "127.0.0.1"
    $port = 8102
    $configPath = Join-Path $dir "config.json"
    if (Test-Path -LiteralPath $configPath) {
        try {
            $cfg = Get-Content -LiteralPath $configPath -Raw -Encoding UTF8 | ConvertFrom-Json
            if ($cfg.port) { $port = [int]$cfg.port }
            if ($cfg.host -and $cfg.host -ne "0.0.0.0" -and $cfg.host -ne "::") {
                $address = [string]$cfg.host
            }
        }
        catch {
            Write-Host "  无法解析记忆配置：$configPath，按 127.0.0.1:$port 处理" -ForegroundColor Yellow
        }
    }
    return [pscustomobject]@{
        Dir = $dir
        Address = $address
        Port = $port
        Url = ("http://{0}:{1}" -f $address, $port)
    }
}

function Test-MemoryHealthy {
    $mem = Get-MemoryInfo
    try {
        $health = Invoke-RestMethod -Uri ("{0}/health" -f $mem.Url) -TimeoutSec 2
        return ($health.status -eq "ok")
    }
    catch {
        return $false
    }
}

function Wait-MemoryHealthy([int]$TimeoutSeconds = 10) {
    $mem = Get-MemoryInfo
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    while ((Get-Date) -lt $deadline) {
        try {
            $health = Invoke-RestMethod -Uri ("{0}/health" -f $mem.Url) -TimeoutSec 2
            if ($health.status -eq "ok") {
                Write-Host ("  memory：健康（{0}，chats={1}，messages={2}）" -f $mem.Url, $health.chats, $health.messages)
                return $true
            }
        }
        catch { }
        Start-Sleep -Milliseconds 250
    }
    return $false
}

function Start-Memory {
    $mem = Get-MemoryInfo
    if (Test-MemoryHealthy) {
        Write-Host "  memory：已运行且健康，跳过"
        return
    }
    $memApp = @($Apps | Where-Object { $_.Id -eq "memory" }) | Select-Object -First 1
    if ($null -eq $memApp) {
        Write-Host "  memory：未找到应用配置" -ForegroundColor Yellow
        return
    }
    if (@(Get-AppProcesses $memApp).Count -gt 0) {
        # 已有进程可能仍在启动中，先给它几秒
        if (Wait-MemoryHealthy 5) { return }
    }
    if (-not (Start-One $memApp)) {
        Write-Host "  memory：启动失败，记忆功能将降级" -ForegroundColor Yellow
        return
    }
    if (-not (Wait-MemoryHealthy 10)) {
        Write-Host "  memory：健康检查失败，记忆功能将降级（日志：HandWeChat-Memory\data\logs\memory.log）" -ForegroundColor Yellow
    }
}

function Start-Database {    $db = Get-DatabaseInfo
    if (Test-DatabaseHealthy) {
        Write-Host "  database：已运行且健康，跳过"
        return
    }
    $dbApp = @($Apps | Where-Object { $_.Id -eq "database" }) | Select-Object -First 1
    if ($null -eq $dbApp) {
        throw "未找到 database 应用配置"
    }
    if (@(Get-AppProcesses $dbApp).Count -gt 0) {
        # 已有进程可能仍在启动中，先给它几秒，避免误杀正在初始化的实例
        if (Wait-DatabaseHealthy 5) { return }
    }
    if (-not (Start-One $dbApp)) {
        throw ("数据库启动失败：{0}" -f $db.Dir)
    }
    if (-not (Wait-DatabaseHealthy 10)) {
        throw ("数据库健康检查失败：{0}（日志：{1}）" -f $db.Url, (Join-Path $db.Dir "data\logs\database.log"))
    }
}

# Args 里的 {script} 会替换成应用的绝对脚本路径，便于按命令行精确识别进程
$Apps = @(
    [pscustomobject]@{ Id = "database";    Dir = "HandWeChat-Database";    Venv = $false; Args = @("-X", "utf8", "-m", "handwechat_database", "--config", "config.json"); Match = "handwechat_database"; Gateway = $false }
    [pscustomobject]@{ Id = "memory";      Dir = "HandWeChat-Memory";      Venv = $false; Args = @("-X", "utf8", "-m", "handwechat_memory", "--config", "config.json"); Match = "handwechat_memory"; Gateway = $false }
    [pscustomobject]@{ Id = "dispatch";    Dir = "HandWeChat-Dispatch";    Venv = $false; Args = @("-m", "handwechat_dispatch", "run", "--config", "config.json"); Match = "handwechat_dispatch" }
    [pscustomobject]@{ Id = "anti-recall"; Dir = "HandWeChat-AntiRecall";  Venv = $false; Args = @("{script}"); Match = "HandWeChat-AntiRecall\main.py" }
    [pscustomobject]@{ Id = "images";      Dir = "HandWeChat-Images";      Venv = $false; Args = @("{script}"); Match = "HandWeChat-Images\main.py" }
    [pscustomobject]@{ Id = "number-bomb"; Dir = "HandWeChat-NumBomb";     Venv = $false; Args = @("{script}"); Match = "HandWeChat-NumBomb\main.py" }
    [pscustomobject]@{ Id = "reminder";    Dir = "HandWeChat-Remind";      Venv = $false; Args = @("{script}"); Match = "HandWeChat-Remind\main.py" }
	[pscustomobject]@{ Id = "dice-game";   Dir = "HandWeChat-DisBo";       Venv = $false; Args = @("{script}"); Match = "HandWeChat-DisBo\main.py" }
    [pscustomobject]@{ Id = "social-game"; Dir = "HandWeChat-SocialGame";              Venv = $false; Args = @("-X", "utf8", "-m", "game.main"); Match = "game.main" }
    [pscustomobject]@{ Id = "llm-chat";    Dir = "HandWeChat-LlmChat";         Venv = $true;  Args = @("-m", "handwechat_llm", "--config", "config.json"); Match = "handwechat_llm" }
    [pscustomobject]@{ Id = "monopoly";    Dir = "HandWeChat-Monopoly";    Venv = $true;  Args = @("-m", "monopoly"); Match = "-m monopoly" }
    [pscustomobject]@{ Id = "stock-game";  Dir = "HandWeChat-VirtualFinancialSystem"; Venv = $true; Args = @("-m", "stock_game", "--config", "config.json"); Match = "-m stock_game" }
    [pscustomobject]@{ Id = "license-bot"; Dir = "..\WindowUse\server";       Venv = $true;  Args = @("{script}", "--gateway-url", $LicenseGateway); Match = "wx_license_bot.py" }
)

$Scripts = @{
    "anti-recall" = "main.py"
    "images"      = "main.py"
    "number-bomb" = "main.py"
    "reminder"    = "main.py"
	"dice-game"   = "main.py"
    "license-bot" = "wx_license_bot.py"
}

function Get-TargetApps {
    $raw = ($App -join ",")
    if (-not $raw) { return $Apps }
    $wanted = @($raw -split "," | ForEach-Object { $_.Trim() } | Where-Object { $_ })
    $hit = @($Apps | Where-Object { $wanted -contains $_.Id })
    if ($hit.Count -eq 0) {
        throw "未知应用：$raw。可选：$($Apps.Id -join ', ')"
    }
    return $hit
}

function Get-Launch($app) {
    $dir = Join-Path $Root $app.Dir
    $python = $PythonGlobal
    if ($app.Venv) { $python = Join-Path $dir ".venv\Scripts\python.exe" }
    $args = @()
    foreach ($item in $app.Args) {
        if ($item -eq "{script}") {
            $args += (Join-Path $dir $Scripts[$app.Id])
        }
        else {
            $args += $item
        }
    }
    return [pscustomobject]@{ Dir = $dir; Python = $python; Args = $args }
}

function Get-AppProcesses($app) {
    $procs = @(Get-CimInstance Win32_Process -Filter "Name = 'python.exe' OR Name = 'pythonw.exe'" -ErrorAction SilentlyContinue |
            Where-Object {
                $_.CommandLine -and $_.CommandLine.ToLower().Contains($app.Match.ToLower())
            })
    if ($procs.Count -eq 0) { return @() }
    # venv 的 python.exe 会再拉起真实解释器，父子进程算同一个实例
    $ids = @($procs | ForEach-Object { $_.ProcessId })
    $roots = @($procs | Where-Object { $ids -notcontains $_.ParentProcessId })
    if ($roots.Count -gt 0) { return $roots }
    return $procs
}

function Stop-One($app) {
    $procs = @(Get-AppProcesses $app)
    if ($procs.Count -eq 0) {
        Write-Host "  $($app.Id)：未运行"
        return $false
    }
    $procIds = @($procs | ForEach-Object { $_.ProcessId })
    foreach ($procId in $procIds) {
        & taskkill /PID $procId /T /F *> $null
    }
    # 等进程真正退出，避免重启时新旧实例抢连接
    for ($i = 0; $i -lt 20; $i++) {
        Start-Sleep -Milliseconds 150
        if (@(Get-AppProcesses $app).Count -eq 0) { break }
    }
    Write-Host "  $($app.Id)：已停止（PID $($procIds -join ', ')）"
    return $true
}

function Start-One($app) {
    if ($app.Id -eq "database" -and (Test-DatabaseHealthy)) {
        Write-Host "  $($app.Id)：已运行且健康，跳过"
        return $true
    }
    $launch = Get-Launch $app
    if (-not (Test-Path -LiteralPath $launch.Dir)) {
        Write-Host "  $($app.Id)：目录不存在 $($launch.Dir)" -ForegroundColor Yellow
        return $false
    }
    if (-not (Test-Path -LiteralPath $launch.Python)) {
        Write-Host "  $($app.Id)：找不到 Python $($launch.Python)" -ForegroundColor Yellow
        return $false
    }

    $running = @(Get-AppProcesses $app)
    if ($running.Count -gt 0) {
        Write-Host "  $($app.Id)：已有 $($running.Count) 个实例（PID $(($running | ForEach-Object { $_.ProcessId }) -join ', ')），先停止再启动"
        Stop-One $app | Out-Null
    }

    $argList = @()
    foreach ($item in $launch.Args) {
        if ($item -match "\s") { $argList += '"' + $item + '"' } else { $argList += $item }
    }
    Start-Process -FilePath $launch.Python -ArgumentList ($argList -join " ") `
        -WorkingDirectory $launch.Dir -WindowStyle Minimized | Out-Null
    Write-Host "  $($app.Id)：已启动"
    Start-Sleep -Milliseconds 400
    return $true
}

function Invoke-Start {
    Write-Host "启动下游应用："
    $targets = @(Get-TargetApps)
    Start-Database
    $needMemory = @($targets | Where-Object { $_.Id -ne "database" }).Count -gt 0
    if ($needMemory) { Start-Memory }
    $ok = 0
    foreach ($app in @($targets | Where-Object { $_.Id -ne "database" -and $_.Id -ne "memory" })) {
        if (Start-One $app) { $ok++ }
    }
    Write-Host "完成：数据库与记忆服务已就绪，$ok 个应用已启动"
}

function Invoke-Stop {
    Write-Host "停止下游应用："
    $targets = @(Get-TargetApps)
    $explicit = $App.Count -gt 0
    foreach ($app in $targets) {
        if ($app.Id -eq "database" -and -not $explicit) { continue }
        if ($app.Id -eq "memory" -and -not $explicit) { continue }
        Stop-One $app | Out-Null
    }
    if (-not $explicit -and (Test-DatabaseHealthy)) {
        Write-Host "  database：保持运行（如需停止：apps.bat stop database）"
    }
    if (-not $explicit -and (Test-MemoryHealthy)) {
        Write-Host "  memory：保持运行（如需停止：apps.bat stop memory）"
    }
}

function Get-GatewayStatus {
    try {
        return Invoke-RestMethod -Uri "$GatewayUrl/api/v1/gateway/status" -TimeoutSec 3
    }
    catch {
        return $null
    }
}

function Invoke-Status {
    $db = Get-DatabaseInfo
    if (Test-DatabaseHealthy) {
        $detail = ""
        try {
            $health = Invoke-RestMethod -Uri ("{0}/health" -f $db.Url) -TimeoutSec 2
            $detail = "  players=$($health.players)  groups=$($health.groups)"
        }
        catch { }
        Write-Host "数据库：在线（$($db.Url)$detail）"
    }
    else {
        Write-Host "数据库：离线（$($db.Url)）" -ForegroundColor Yellow
    }

    $mem = Get-MemoryInfo
    if (Test-MemoryHealthy) {
        $detail = ""
        try {
            $health = Invoke-RestMethod -Uri ("{0}/health" -f $mem.Url) -TimeoutSec 2
            $detail = "  chats=$($health.chats)  messages=$($health.messages)  compression=$($health.compression)"
        }
        catch { }
        Write-Host "记忆：在线（$($mem.Url)$detail）"
    }
    else {
        Write-Host "记忆：离线（$($mem.Url)），相关应用会降级为无历史上下文" -ForegroundColor Yellow
    }

    $status = Get-GatewayStatus
    if ($status -eq $null) {
        Write-Host "网关不可达：$GatewayUrl" -ForegroundColor Yellow
    }
    else {
        Write-Host "网关：$GatewayUrl  上游连接=$($status.upstream.connected)  队列=$($status.queue.size)/$($status.queue.capacity)"
    }
    Write-Host ""
    Write-Host ("{0,-14} {1,-16} {2}" -f "应用", "本地进程", "网关")
    foreach ($app in @(Get-TargetApps | Where-Object { $_.Id -ne "database" -and $_.Id -ne "memory" })) {
        $procs = @(Get-AppProcesses $app)
        $local = if ($procs.Count -eq 0) { "-" } else { "PID $(($procs | ForEach-Object { $_.ProcessId }) -join ', ')" }
        $remote = "-"
        if ($status -ne $null) {
            $entry = $status.apps | Where-Object { $_.id -eq $app.Id } | Select-Object -First 1
            if ($entry) { if ($entry.connected) { $remote = "在线" } else { $remote = "离线" } }
            else { $remote = "未注册" }
        }
        Write-Host ("{0,-14} {1,-16} {2}" -f $app.Id, $local, $remote)
    }
}

function Show-Menu {
    Write-Host ""
    Write-Host "HandWeChat 下游应用"
    Write-Host "  1) 启动全部"
    Write-Host "  2) 停止全部"
    Write-Host "  3) 重启全部"
    Write-Host "  4) 查看状态"
    Write-Host "  0) 退出"
}

if (-not $Action) {
    while ($true) {
        Show-Menu
        $choice = Read-Host "请选择"
        switch ($choice) {
            "1" { Invoke-Start }
            "2" { Invoke-Stop }
            "3" { Invoke-Stop; Start-Sleep -Seconds 1; Invoke-Start }
            "4" { Invoke-Status }
            "0" { return }
            default { Write-Host "无效选择" -ForegroundColor Yellow }
        }
    }
}

switch ($Action.ToLower()) {
    "start" { Invoke-Start }
    "stop" { Invoke-Stop }
    "restart" { Invoke-Stop; Start-Sleep -Seconds 1; Invoke-Start }
    "status" { Invoke-Status }
    default { throw "未知操作：$Action（可用：start / stop / restart / status）" }
}
