@echo off
chcp 65001 >nul
set "BASE_DIR=%~dp0"
set "PYW_EXE=%BASE_DIR%Strata\terminal\current\python\pythonw.exe"
if not exist "%PYW_EXE%" set "PYW_EXE=%BASE_DIR%terminal\current\python\pythonw.exe"
set "TUNER_PY=%BASE_DIR%Strata\tuner_server.py"
if not exist "%TUNER_PY%" set "TUNER_PY=%BASE_DIR%tuner_server.py"
if "%~1"=="stop" (
    powershell -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { ($_.CommandLine -match 'tuner_server\.py') -or ($_.Name -in @('strata.exe','strata-vision.exe')) -or ($_.CommandLine -match 'strata(\.exe)?\s+serve\b') } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
    echo 已停止后台静默运行的 Strata 控制台与模型服务。
    exit /b 0
)
start "" "%PYW_EXE%" "%TUNER_PY%" 8081 --autostart
echo 已在后台静默启动 Strata 统一控制台 (http://127.0.0.1:8081/) 与模型服务，无黑框窗口。
timeout /t 2 >nul
