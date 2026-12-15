@echo off
chcp 65001 >nul
title Install Strata_tune to Target Strata
powershell -NoExit -ExecutionPolicy Bypass -File "%~dp0install_to_strata.ps1" -ApplyOptimalParams
