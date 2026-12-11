# Enterprise AI Digital Assistant - Stop Script (PowerShell)
param(
    [switch]$DryRun,
    [switch]$NoPause
)

$ErrorActionPreference = "Stop"
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
try {
    [Console]::OutputEncoding = $utf8NoBom
} catch {
}
try {
    [Console]::InputEncoding = $utf8NoBom
} catch {
}
$OutputEncoding = $utf8NoBom
try {
    [Console]::Title = "停止企业级数字员工平台 - 前后端服务"
} catch {
}

$ScriptRoot = if ($PSScriptRoot) { $PSScriptRoot } else { Split-Path -Parent $MyInvocation.MyCommand.Definition }
$RootDir = Split-Path -Parent $ScriptRoot
Set-Location $RootDir

$PortFile = Join-Path $RootDir "logs\backend_port.txt"

function Wait-StopPause {
    param(
        [switch]$DryRunFlag,
        [switch]$NoPauseFlag
    )
    if ($DryRunFlag -or $NoPauseFlag) {
        return
    }
    $isRedirected = $false
    try {
        $isRedirected = [Console]::IsInputRedirected
    } catch {
        $isRedirected = $true
    }
    if (-not $isRedirected -and [Environment]::UserInteractive) {
        try {
            [void](Read-Host "按回车键关闭窗口...")
        } catch {
        }
    }
}

function Get-ListeningSocketSnapshot {
    $records = New-Object System.Collections.ArrayList
    $netTcpAvailable = $null -ne (Get-Command Get-NetTCPConnection -ErrorAction SilentlyContinue)
    if ($netTcpAvailable) {
        try {
            $conns = Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue
            foreach ($conn in $conns) {
                $procId = 0
                $localPort = 0
                if ([int]::TryParse([string]$conn.OwningProcess, [ref]$procId) -and [int]::TryParse([string]$conn.LocalPort, [ref]$localPort)) {
                    if ($procId -gt 0 -and $procId -ne $PID) {
                        [void]$records.Add([PSCustomObject]@{
                            LocalPort = $localPort
                            OwningPid = $procId
                        })
                    }
                }
            }
            return ,$records.ToArray()
        } catch {
            $records.Clear()
        }
    }

    $prevPreference = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        $netstatLines = & netstat.exe -aon 2>$null
    } finally {
        $ErrorActionPreference = $prevPreference
    }
    foreach ($line in $netstatLines) {
        if ($line -match '^\s*TCP\s+\S+:(\d+)\s+\S+\s+LISTENING\s+(\d+)\s*$') {
            $localPort = [int]$Matches[1]
            $procId = [int]$Matches[2]
            if ($procId -gt 0 -and $procId -ne $PID) {
                [void]$records.Add([PSCustomObject]@{
                    LocalPort = $localPort
                    OwningPid = $procId
                })
            }
        }
    }
    return ,$records.ToArray()
}

function Get-ListeningPidsForPort {
    param(
        [int]$Port,
        [object[]]$Snapshot = $null
    )
    if ($Port -lt 1 -or $Port -gt 65535) {
        return @()
    }
    $source = if ($null -ne $Snapshot) { $Snapshot } else { Get-ListeningSocketSnapshot }
    $pids = @(
        $source |
            Where-Object { $_.LocalPort -eq $Port -and $_.OwningPid -gt 0 -and $_.OwningPid -ne $PID } |
            ForEach-Object { [int]$_.OwningPid } |
            Sort-Object -Unique
    )
    return $pids
}

function Stop-PortListeners {
    param(
        [int]$Port,
        [string]$RoleLabel,
        [object[]]$Snapshot = $null,
        [switch]$DryRunMode
    )
    $targetPids = Get-ListeningPidsForPort -Port $Port -Snapshot $Snapshot
    foreach ($targetPid in $targetPids) {
        if ($DryRunMode) {
            Write-Host "    [DRY-RUN] 发现${RoleLabel}监听进程 [端口: $Port, PID: $targetPid] (未执行终止)" -ForegroundColor DarkYellow
            continue
        }
        Write-Host "    正在终止${RoleLabel}进程 [端口: $Port, PID: $targetPid]" -ForegroundColor Yellow
        $prevPreference = $ErrorActionPreference
        $ErrorActionPreference = "Continue"
        try {
            & taskkill.exe /f /t /pid $targetPid 2>$null | Out-Null
        } finally {
            $ErrorActionPreference = $prevPreference
        }
    }
}

function Stop-TerminalWindows {
    param([switch]$DryRunMode)
    if ($DryRunMode) {
        Write-Host "[DRY-RUN] 跳过关闭窗口标题为 Backend-FastAPI* 与 Frontend-Vue3* 的终端进程树。" -ForegroundColor Yellow
        return
    }
    $prevPreference = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        & taskkill.exe /f /t /fi "WINDOWTITLE eq Backend-FastAPI*" 2>$null | Out-Null
        & taskkill.exe /f /t /fi "WINDOWTITLE eq Frontend-Vue3*" 2>$null | Out-Null
    } finally {
        $ErrorActionPreference = $prevPreference
    }
}

function Invoke-StopMain {
    Write-Host "=================================================================" -ForegroundColor Cyan
    Write-Host "  正在停止前后端服务 [FastAPI + Vue3]..." -ForegroundColor Cyan
    Write-Host "=================================================================" -ForegroundColor Cyan
    Write-Host ""

    if ($DryRun) {
        Write-Host "[DRY-RUN] 模式已启用：仅探测待清理端口与窗口，不执行终止或删文件。" -ForegroundColor Yellow
    }

    $snapshot = Get-ListeningSocketSnapshot

    Write-Host "[*] 正在停止后端端口对应进程 (8000 / 备选端口 / 动态记录端口)..." -ForegroundColor Yellow
    $backendPorts = @(8000, 18000, 18001, 28000, 38000, 8080)
    foreach ($port in $backendPorts) {
        Stop-PortListeners -Port $port -RoleLabel "后端" -Snapshot $snapshot -DryRunMode:$DryRun
    }

    if ($env:BACKEND_PORT) {
        $envPort = 0
        if ([int]::TryParse($env:BACKEND_PORT.Trim(), [ref]$envPort) -and $envPort -ge 1 -and $envPort -le 65535) {
            Stop-PortListeners -Port $envPort -RoleLabel "后端-BACKEND_PORT" -Snapshot $snapshot -DryRunMode:$DryRun
        }
    }

    if (Test-Path $PortFile) {
        $portLines = @(Get-Content -Path $PortFile -Encoding UTF8 -ErrorAction SilentlyContinue)
        foreach ($line in $portLines) {
            $token = ($line.Trim() -split '\s+')[0]
            $recordedPort = 0
            if ([int]::TryParse($token, [ref]$recordedPort) -and $recordedPort -ge 1 -and $recordedPort -le 65535) {
                Stop-PortListeners -Port $recordedPort -RoleLabel "后端-记录端口" -Snapshot $snapshot -DryRunMode:$DryRun
            }
        }
        if ($DryRun) {
            Write-Host "[DRY-RUN] 检测到端口记录文件 $PortFile (未执行删除)" -ForegroundColor DarkYellow
        } else {
            Remove-Item -Path $PortFile -Force -ErrorAction SilentlyContinue
        }
    }

    Write-Host "[*] 正在停止前端相关端口对应进程 (3001 / 3000 / 30010 / 30001 / 8081 / 5173)..." -ForegroundColor Yellow
    $frontendPorts = @(3001, 3000, 30010, 30001, 8081, 5173)
    foreach ($port in $frontendPorts) {
        Stop-PortListeners -Port $port -RoleLabel "前端" -Snapshot $snapshot -DryRunMode:$DryRun
    }

    Write-Host "[*] 正在关闭前后端终端窗口..." -ForegroundColor Yellow
    Stop-TerminalWindows -DryRunMode:$DryRun

    Write-Host ""
    Write-Host "=================================================================" -ForegroundColor Green
    if ($DryRun) {
        Write-Host "  [DRY-RUN] 服务停止检查完成（未终止任何进程）！" -ForegroundColor Green
    } else {
        Write-Host "  前后端服务进程已全部停止！" -ForegroundColor Green
    }
    Write-Host "=================================================================" -ForegroundColor Green
    Write-Host ""

    Wait-StopPause -DryRunFlag:$DryRun -NoPauseFlag:$NoPause
    return 0
}

$exitCode = Invoke-StopMain
exit $exitCode
