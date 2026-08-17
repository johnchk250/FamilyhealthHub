@echo off
setlocal
cd /d "%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0Import-From-v1.ps1"
if errorlevel 1 pause
endlocal
