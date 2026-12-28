@echo off
rem Double-click me on Windows. Takes MediaGrab off the NAS. Your movies and shows stay.
title Remove MediaGrab
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0nas\windows.ps1" remove
echo.
pause
