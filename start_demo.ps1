# Enterprise AI Digital Assistant - Interactive Demo Launcher (PowerShell)
param(
    [string]$Mode = ""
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

$RootDir = Split-Path -Parent $MyInvocation.MyCommand.Definition
Set-Location $RootDir

Write-Host "=================================================================" -ForegroundColor Cyan
Write-Host "   企业级 AI 数字员工助手 - 交互 Demo 启动器" -ForegroundColor Cyan
Write-Host "=================================================================" -ForegroundColor Cyan

$PythonExe = Join-Path $RootDir "backend\.venv\Scripts\python.exe"
$UvicornExe = Join-Path $RootDir "backend\.venv\Scripts\uvicorn.exe"
$ResolvePortScript = Join-Path $RootDir "scripts\resolve_port.py"
$LogDir = Join-Path $RootDir "logs"
$PortFile = Join-Path $LogDir "backend_port.txt"

if (-not (Test-Path $PythonExe)) {
    Write-Host "[-] 未找到虚拟环境 Python: $PythonExe" -ForegroundColor Red
    exit 1
}

if (-not (Test-Path $UvicornExe)) {
    Write-Host "[-] 未找到 Uvicorn 可执行文件: $UvicornExe" -ForegroundColor Red
    exit 1
}

if (-not (Test-Path $ResolvePortScript)) {
    Write-Host "[-] 未找到端口探测脚本: $ResolvePortScript" -ForegroundColor Red
    exit 1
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
    $portText = (($rawOutput | Out-String).Trim() -split "\r?\n")[-1].Trim()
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

# 交互式选择菜单（如果未传入 -Mode 参数）
if (-not $Mode) {
    Write-Host "请选择需要启动的交互模式：" -ForegroundColor Yellow
    Write-Host "  [1] 启动完整 Web UI 实时交互 (FastAPI + Vue3 界面) [默认]" -ForegroundColor Green
    Write-Host "  [2] 运行 CLI 端到端全链路闭环自动化演练脚本"
    Write-Host "  [3] 仅启动 FastAPI 后端服务 (自动探测可用端口，优先 8000)"
    Write-Host "-----------------------------------------------------------------" -ForegroundColor Gray
    try {
        $choice = Read-Host "请输入编号 [1-3] (直接按回车默认选择 1)"
    } catch {
        $choice = "1"
    }
    $choice = if ($null -eq $choice) { "" } else { $choice.Trim() }

    if ($choice -eq "2") {
        $Mode = "cli"
    } elseif ($choice -eq "3") {
        $Mode = "backend"
    } else {
        $Mode = "web"
    }
}

if ($Mode -eq "cli") {
    Write-Host "[*] 启动模式: CLI 端到端全链路闭环自动化演示..." -ForegroundColor Yellow
    $env:PYTHONPATH = "."
    & $PythonExe "backend\scripts\demo_e2e_closed_loop.py"
    exit $LASTEXITCODE
}

if ($Mode -eq "backend") {
    $ResolvedPort = Resolve-BackendPort
    Save-BackendPortFile -Port $ResolvedPort
    $env:PYTHONPATH = "."
    $env:OPENBLAS_NUM_THREADS = "1"
    $env:OMP_NUM_THREADS = "1"
    $env:MKL_NUM_THREADS = "1"
    $env:BACKEND_PORT = "$ResolvedPort"
    try {
        [Console]::Title = "Backend-FastAPI"
    } catch {
    }

    Write-Host "[*] 启动模式: 仅后端服务 (FastAPI / Swagger API)..." -ForegroundColor Yellow
    Write-Host "[*] 服务地址: http://127.0.0.1:$ResolvedPort" -ForegroundColor Green
    Write-Host "[*] Swagger 文档: http://127.0.0.1:$ResolvedPort/docs" -ForegroundColor Green
    Write-Host "[*] 健康检查: http://127.0.0.1:$ResolvedPort/api/v1/health" -ForegroundColor Green
    & $UvicornExe "backend.main:app" --host 127.0.0.1 --port $ResolvedPort --reload --reload-dir backend
    exit $LASTEXITCODE
}

if ($Mode -eq "web") {
    $ResolvedPort = Resolve-BackendPort
    Save-BackendPortFile -Port $ResolvedPort
    $ProxyTarget = "http://127.0.0.1:$ResolvedPort"
    $EscapedRootDir = $RootDir.Replace("'", "''")
    $EscapedUvicornExe = $UvicornExe.Replace("'", "''")

    Write-Host "[*] 启动模式: 完整 Web UI 实时流式交互界面..." -ForegroundColor Yellow
    Write-Host "[1/2] 正在新窗口启动 FastAPI 后端服务 (Port $ResolvedPort)..." -ForegroundColor Cyan
    $BackendCmd = "Set-Location '$EscapedRootDir'; [Console]::Title='Backend-FastAPI'; [Console]::OutputEncoding=[System.Text.Encoding]::UTF8; `$env:PYTHONPATH='.'; `$env:OPENBLAS_NUM_THREADS='1'; `$env:OMP_NUM_THREADS='1'; `$env:MKL_NUM_THREADS='1'; `$env:BACKEND_PORT='$ResolvedPort'; Write-Host 'FastAPI Backend Running on $ProxyTarget' -ForegroundColor Green; & '$EscapedUvicornExe' backend.main:app --host 127.0.0.1 --port $ResolvedPort --reload --reload-dir backend"
    Start-Process powershell.exe -ArgumentList "-NoExit", "-Command", $BackendCmd

    Write-Host "[2/2] 正在新窗口启动 Vue3 前端界面 (代理目标: $ProxyTarget, 端口优先 3001 自适应)..." -ForegroundColor Cyan
    $FrontendCmd = "Set-Location '$EscapedRootDir\frontend'; [Console]::Title='Frontend-Vue3'; [Console]::OutputEncoding=[System.Text.Encoding]::UTF8; `$env:BACKEND_PORT='$ResolvedPort'; `$env:VITE_API_PROXY_TARGET='$ProxyTarget'; Write-Host 'Vue3 Frontend Starting (Proxy -> $ProxyTarget)...' -ForegroundColor Green; npm.cmd run dev"
    Start-Process powershell.exe -ArgumentList "-NoExit", "-Command", $FrontendCmd

    Write-Host ""
    Write-Host "=================================================================" -ForegroundColor Green
    Write-Host "[+] 交互环境已在新窗口中成功启动！" -ForegroundColor Green
    Write-Host "  - 前端访问地址:   http://localhost:3001 (若被系统占用则自动顺延至可用端口)" -ForegroundColor Yellow
    Write-Host "  - 后端服务地址:   http://127.0.0.1:$ResolvedPort" -ForegroundColor Yellow
    Write-Host "  - 后端 API 文档:  http://127.0.0.1:$ResolvedPort/docs" -ForegroundColor Yellow
    Write-Host "  - 后端健康检查:   http://127.0.0.1:$ResolvedPort/api/v1/health" -ForegroundColor Yellow
    Write-Host "=================================================================" -ForegroundColor Green
    Write-Host "提示: 运行 .\stop_app.bat 或关闭弹出的两个 PowerShell 窗口即可停止服务。" -ForegroundColor Gray
    exit 0
}

Write-Host "[-] 未知启动模式: '$Mode' (支持: web, cli, backend)" -ForegroundColor Red
exit 1
