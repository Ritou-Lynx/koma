@echo off
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0stop-echo.ps1"
timeout /t 2 >nul
