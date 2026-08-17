@echo off
setlocal
cd /d "%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0Install-FamilyHealthHub.ps1"
if errorlevel 1 (
  echo.
  echo Installation did not finish. Review the message above.
  pause
)
endlocal
