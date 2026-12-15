@echo off
chcp 65001 >nul
title Strata Unified Control Tuner UI 8081
set "BASE_DIR=%~dp0"
set "PY_EXE=%BASE_DIR%Strata\terminal\current\python\python.exe"
if not exist "%PY_EXE%" set "PY_EXE=%BASE_DIR%terminal\current\python\python.exe"
set "TUNER_PY=%BASE_DIR%Strata\tuner_server.py"
if not exist "%TUNER_PY%" set "TUNER_PY=%BASE_DIR%tuner_server.py"
if "%~1"=="--help" goto :run_py
if "%~1"=="-h" goto :run_py
start "" "http://127.0.0.1:8081/"
:run_py
"%PY_EXE%" "%TUNER_PY%" %*
if not "%~1"=="--help" if not "%~1"=="-h" pause
