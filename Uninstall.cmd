@echo off
rem Runs SimRC's uninstall script. -ExecutionPolicy Bypass applies to this one script only.
title SimRC uninstall
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup\uninstall.ps1"
echo.
pause
