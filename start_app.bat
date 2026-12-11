@echo off
setlocal EnableExtensions
cd /d "%~dp0"
set "PS_SCRIPT=%~dp0scripts\start_app.ps1"
if not exist "%PS_SCRIPT%" goto MISSING_SCRIPT
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%PS_SCRIPT%" %*
exit /b %errorlevel%

:MISSING_SCRIPT
echo [ERROR] Launcher script not found: "%PS_SCRIPT%"
exit /b 1
