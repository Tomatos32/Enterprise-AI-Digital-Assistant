# Enterprise AI Digital Assistant - App Launcher (PowerShell)
param(
    [string]$Mode = "",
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
    [Console]::Title = "启动企业级数字员工平台 - 前后端服务"
} catch {
}

$ScriptRoot = if ($PSScriptRoot) { $PSScriptRoot } else { Split-Path -Parent $MyInvocation.MyCommand.Definition }
$RootDir = Split-Path -Parent $ScriptRoot
Set-Location $RootDir

$PythonExe = Join-Path $RootDir "backend\.venv\Scripts\python.exe"
$UvicornExe = Join-Path $RootDir "backend\.venv\Scripts\uvicorn.exe"
$ResolvePortScript = Join-Path $RootDir "scripts\resolve_port.py"
$FrontendDir = Join-Path $RootDir "frontend"
$LogDir = Join-Path $RootDir "logs"
$PortFile = Join-Path $LogDir "backend_port.txt"

function Wait-LauncherPause {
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

function Test-LauncherPrerequisites {
    if (-not (Test-Path $PythonExe)) {
        Write-Host "[ERROR] 未找到虚拟环境 Python: `"$PythonExe`"" -ForegroundColor Red
        Write-Host "        请先创建并安装 backend\.venv 依赖后再试。" -ForegroundColor Red
        return $false
    }
    if (-not (Test-Path $UvicornExe)) {
        Write-Host "[ERROR] 未找到 Uvicorn 可执行文件: `"$UvicornExe`"" -ForegroundColor Red
        Write-Host "        请先在 backend\.venv 中安装 uvicorn 依赖后再试。" -ForegroundColor Red
        return $false
    }
    if (-not (Test-Path $ResolvePortScript)) {
        Write-Host "[ERROR] 未找到端口探测脚本: `"$ResolvePortScript`"" -ForegroundColor Red
        return $false
    }
    if (-not (Test-Path $FrontendDir)) {
        Write-Host "[ERROR] 未找到前端目录: `"$FrontendDir`"" -ForegroundColor Red
        return $false
    }
    return $true
}

function Resolve-BackendPort {
    $prevPreference = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        $rawOutput = & $PythonExe $ResolvePortScript
        $exitCode = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $prevPreference
    }
    if ($exitCode -ne 0) {
        throw "端口探测失败 (退出码: $exitCode)"
    }
    $lines = @(
        ($rawOutput | Out-String) -split "\r?\n" |
            ForEach-Object { $_.Trim() } |
            Where-Object { $_ -ne "" }
    )
    if ($lines.Count -eq 0) {
        throw "端口探测未返回任何输出"
    }
    $portText = $lines[-1]
    $parsedPort = 0
    if (-not [int]::TryParse($portText, [ref]$parsedPort) -or $parsedPort -lt 1 -or $parsedPort -gt 65535) {
        throw "端口探测输出无效: '$portText'"
    }
    return $parsedPort
}

function Save-BackendPortFile {
    param([int]$Port)
    if (-not (Test-Path $LogDir)) {
        New-Item -ItemType Directory -Path $LogDir -Force | Out-Null
    }
    [System.IO.File]::WriteAllText($PortFile, "$Port`r`n", (New-Object System.Text.UTF8Encoding($false)))
}

function Resolve-UiSelection {
    param([string]$RequestedMode)
    $trimmedMode = if ($null -eq $RequestedMode) { "" } else { $RequestedMode.Trim() }
    if ($trimmedMode -ne "") {
        switch ($trimmedMode.ToLowerInvariant()) {
            "1" {
                return @{
                    FrontendCmd = "npm run dev"
                    ModeName    = "自研沉浸式 Copilot 模式"
                    Code        = "1"
                }
            }
            "copilot" {
                return @{
                    FrontendCmd = "npm run dev"
                    ModeName    = "自研沉浸式 Copilot 模式"
                    Code        = "1"
                }
            }
            "2" {
                return @{
                    FrontendCmd = "npm run dev:dify"
                    ModeName    = "Dify 托管前台模式"
                    Code        = "2"
                }
            }
            "dify" {
                return @{
                    FrontendCmd = "npm run dev:dify"
                    ModeName    = "Dify 托管前台模式"
                    Code        = "2"
                }
            }
            default {
                throw "未知前端启动模式: '$trimmedMode' (支持: 1, copilot, 2, dify)"
            }
        }
    }

    Write-Host "请选择前端启动模式：" -ForegroundColor Yellow
    Write-Host "  [1] 启动自研沉浸式 Copilot 界面 [默认推荐]" -ForegroundColor Green
    Write-Host "  [2] 启动 Dify 托管前台模式"
    Write-Host ""
    $choice = ""
    try {
        $choice = Read-Host "请输入选项 1 或 2 (直接回车默认选择 1)"
    } catch {
        $choice = ""
    }
    if ($null -eq $choice) {
        $choice = ""
    }
    $choice = $choice.Trim()

    if ($choice -eq "2" -or $choice.ToLowerInvariant() -eq "dify") {
        return @{
            FrontendCmd = "npm run dev:dify"
            ModeName    = "Dify 托管前台模式"
            Code        = "2"
        }
    }
    if ($choice -ne "" -and $choice -ne "1" -and $choice.ToLowerInvariant() -ne "copilot") {
        Write-Host "[!] 未识别选项 '$choice'，将默认使用自研沉浸式 Copilot 模式。" -ForegroundColor Yellow
    }
    return @{
        FrontendCmd = "npm run dev"
        ModeName    = "自研沉浸式 Copilot 模式"
        Code        = "1"
    }
}

function Invoke-LauncherMain {
    if (-not (Test-LauncherPrerequisites)) {
        Wait-LauncherPause -DryRunFlag:$DryRun -NoPauseFlag:$NoPause
        return 1
    }

    Write-Host "=================================================================" -ForegroundColor Cyan
    Write-Host "  正在启动企业级 AI 数字员工平台 [FastAPI + Vue3]" -ForegroundColor Cyan
    Write-Host "=================================================================" -ForegroundColor Cyan
    Write-Host ""

    try {
        $selection = Resolve-UiSelection -RequestedMode $Mode
    } catch {
        Write-Host "[ERROR] $($_.Exception.Message)" -ForegroundColor Red
        Wait-LauncherPause -DryRunFlag:$DryRun -NoPauseFlag:$NoPause
        return 1
    }

    $FrontendCmd = $selection.FrontendCmd
    $ModeName = $selection.ModeName

    Write-Host ""
    Write-Host "[*] 已选择前端模式: $ModeName" -ForegroundColor Green
    Write-Host "[*] 正在探测可用后端端口 (优先 8000，自动规避 Windows 保留/占用端口)..." -ForegroundColor Yellow

    try {
        $ResolvedPort = Resolve-BackendPort
    } catch {
        Write-Host "[ERROR] 无法解析可用后端端口，请检查本机网络权限或 BACKEND_PORT 环境变量设置。($($_.Exception.Message))" -ForegroundColor Red
        Wait-LauncherPause -DryRunFlag:$DryRun -NoPauseFlag:$NoPause
        return 1
    }

    $ProxyTarget = "http://127.0.0.1:$ResolvedPort"
    $BackendInner = "title Backend-FastAPI && set `"PYTHONPATH=.`" && set `"OPENBLAS_NUM_THREADS=1`" && set `"OMP_NUM_THREADS=1`" && set `"MKL_NUM_THREADS=1`" && set `"BACKEND_PORT=$ResolvedPort`" && backend\.venv\Scripts\uvicorn.exe backend.main:app --host 127.0.0.1 --port $ResolvedPort --reload --reload-dir backend"
    $FrontendInner = "title Frontend-Vue3 && set `"BACKEND_PORT=$ResolvedPort`" && set `"VITE_API_PROXY_TARGET=$ProxyTarget`" && $FrontendCmd"

    Write-Host "[*] 已锁定后端可用端口: $ResolvedPort" -ForegroundColor Green
    Write-Host ""

    if ($DryRun) {
        Write-Host "[DRY-RUN] 模式已启用：跳过写入 logs\backend_port.txt 与拉起新窗口。" -ForegroundColor Yellow
        Write-Host "[DRY-RUN] Backend WorkingDir : $RootDir"
        Write-Host "[DRY-RUN] Backend Command    : cmd.exe /k `"$BackendInner`""
        Write-Host "[DRY-RUN] Frontend WorkingDir: $FrontendDir"
        Write-Host "[DRY-RUN] Frontend Command   : cmd.exe /k `"$FrontendInner`""
        return 0
    }

    Save-BackendPortFile -Port $ResolvedPort

    Write-Host "[*] [1/2] 正在新窗口启动 FastAPI 后端服务 [端口: $ResolvedPort]..." -ForegroundColor Cyan
    Start-Process -FilePath "cmd.exe" -WorkingDirectory $RootDir -ArgumentList @("/k", "`"$BackendInner`"")

    Write-Host "[*] [2/2] 正在新窗口启动 Vue3 前端服务 [代理目标: $ProxyTarget / 端口: 优先 3001 自适应]..." -ForegroundColor Cyan
    Start-Process -FilePath "cmd.exe" -WorkingDirectory $FrontendDir -ArgumentList @("/k", "`"$FrontendInner`"")

    Write-Host ""
    Write-Host "=================================================================" -ForegroundColor Green
    Write-Host "  前后端服务已在新窗口中成功拉起！" -ForegroundColor Green
    Write-Host "  - 前端访问地址:   http://localhost:3001 (如遇系统内核占用自动顺延)" -ForegroundColor Yellow
    Write-Host "  - 后端服务地址:   http://127.0.0.1:$ResolvedPort" -ForegroundColor Yellow
    Write-Host "  - 后端 API 文档:  http://127.0.0.1:$ResolvedPort/docs" -ForegroundColor Yellow
    Write-Host "  - 后端健康检查:   http://127.0.0.1:$ResolvedPort/api/v1/health" -ForegroundColor Yellow
    Write-Host "=================================================================" -ForegroundColor Green
    Write-Host "提示: 如需停止前后端服务，请运行同目录下的 stop_app.bat" -ForegroundColor Gray
    Write-Host ""

    Wait-LauncherPause -DryRunFlag:$DryRun -NoPauseFlag:$NoPause
    return 0
}

$exitCode = Invoke-LauncherMain
exit $exitCode
