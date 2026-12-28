@echo off
rem Double-click me on Windows. Installs the download tools on the NAS, then opens the setup page.
title Set Up NAS
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0nas\windows.ps1" install
echo.
pause
