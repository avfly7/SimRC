@echo off
rem Runs SimRC's setup script. -ExecutionPolicy Bypass applies to this one script only.
title SimRC setup
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup\setup.ps1"
echo.
pause
