@echo off
chcp 65001 >nul
title Strata Unified Control & Tuner UI (Port 8081)
set "BASE_DIR=%~dp0"
set "PY_EXE=%BASE_DIR%Strata\terminal\current\python\python.exe"
if not exist "%PY_EXE%" set "PY_EXE=%BASE_DIR%terminal\current\python\python.exe"
set "TUNER_PY=%BASE_DIR%Strata\tuner_server.py"
if not exist "%TUNER_PY%" set "TUNER_PY=%BASE_DIR%tuner_server.py"
start "" "http://127.0.0.1:8081/"
"%PY_EXE%" "%TUNER_PY%" 8081 --autostart
pause
