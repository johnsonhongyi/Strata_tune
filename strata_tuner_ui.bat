@echo off
chcp 65001 >nul
title Strata Unified Control Tuner UI
set "BASE_DIR=%~dp0"
set "PY_EXE=%BASE_DIR%Strata\terminal\current\python\python.exe"
if not exist "%PY_EXE%" set "PY_EXE=%BASE_DIR%terminal\current\python\python.exe"
if not exist "%PY_EXE%" set "PY_EXE=%BASE_DIR%..\Strata\terminal\current\python\python.exe"
if not exist "%PY_EXE%" (
    echo [ERROR] Python runtime not found. Please run install_to_strata.bat first or deploy next to Strata folder.
    pause
    exit /b 1
)
set "TUNER_PY=%BASE_DIR%Strata\tuner_server.py"
if not exist "%TUNER_PY%" set "TUNER_PY=%BASE_DIR%tuner_server.py"
"%PY_EXE%" "%TUNER_PY%" %*
if not "%~1"=="--help" if not "%~1"=="-h" pause
