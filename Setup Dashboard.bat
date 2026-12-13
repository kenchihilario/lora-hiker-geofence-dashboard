@echo off
setlocal
title Trailwatch Dashboard - Auto Setup
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\auto_setup.ps1" %*
echo.
pause
