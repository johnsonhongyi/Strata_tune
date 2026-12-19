@echo off
set "BASE_DIR=%~dp0"
set "PYW_EXE=%BASE_DIR%Strata\terminal\current\python\pythonw.exe"
if not exist "%PYW_EXE%" set "PYW_EXE=%BASE_DIR%terminal\current\python\pythonw.exe"
if not exist "%PYW_EXE%" set "PYW_EXE=%BASE_DIR%..\Strata\terminal\current\python\pythonw.exe"
set "TUNER_PY=%BASE_DIR%Strata\tuner_server.py"
if not exist "%TUNER_PY%" set "TUNER_PY=%BASE_DIR%tuner_server.py"

if /i "%~1"=="--help" goto :show_help
if /i "%~1"=="-h" goto :show_help
if /i "%~1"=="/?" goto :show_help
if /i "%~1"=="stop" goto :stop_all

if not exist "%PYW_EXE%" (
    echo [ERROR] pythonw.exe not found. Please run install_to_strata.bat first or deploy next to Strata folder.
    exit /b 1
)
start "" "%PYW_EXE%" "%TUNER_PY%" --autostart
echo Started Strata Tuner UI silently in background (check tuner_service.log or configured port).
timeout /t 2 >nul
exit /b 0

:show_help
echo Strata Silent Background Launcher (Port 8081 + 8080)
echo Usage:
echo   strata_tuner_silent.bat           Start Tuner UI (8081) and Strata (8080) silently without console window
echo   strata_tuner_silent.bat stop      Stop background Tuner UI, Strata, and Vision processes
echo   strata_tuner_silent.bat --help    Show this help message
exit /b 0

:stop_all
powershell -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { ($_.CommandLine -match 'tuner_server\.py') -or ($_.Name -in @('strata.exe','strata-vision.exe')) -or ($_.CommandLine -match 'strata(\.exe|\.py)?\s+serve\b') } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
echo Stopped Strata Tuner UI and Strata server processes.
exit /b 0
