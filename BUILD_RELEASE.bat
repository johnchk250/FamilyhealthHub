@echo off
setlocal
cd /d "%~dp0"
title FamilyHealthHub - Release Builder

echo ===================================================
echo       Family Health Hub - Release Build System
echo ===================================================
echo.
echo  [1] Build Windows Release (.exe)
echo  [2] Build Android Release (.apk)
echo  [3] Build Both (Windows + Android APK)
echo  [4] Exit
echo.
set /p choice="Enter your choice (1-4) [default 1]: "

if "%choice%"=="" set choice=1
if "%choice%"=="1" goto build_windows
if "%choice%"=="2" goto build_apk
if "%choice%"=="3" goto build_both
if "%choice%"=="4" goto done

echo Invalid selection. Exiting.
goto done

:build_windows
echo.
echo Starting Windows Release Build...
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0Build-Windows-Release.ps1"
goto finish

:build_apk
echo.
echo Starting Android APK Release Build...
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0Build-APK-Release.ps1"
goto finish

:build_both
echo.
echo ========================================
echo  Step 1/2: Building Windows Release...
echo ========================================
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0Build-Windows-Release.ps1"
if errorlevel 1 (
    echo [ERROR] Windows build failed.
    goto finish
)
echo.
echo ========================================
echo  Step 2/2: Building Android APK Release...
echo ========================================
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0Build-APK-Release.ps1"
goto finish

:finish
echo.
echo Build script finished.
pause

:done
endlocal
