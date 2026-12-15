@echo off
chcp 65001 >nul
title Strata Server (Auto-Tuned)
powershell -NoExit -ExecutionPolicy Bypass -File "%~dp0start_strata.ps1"
