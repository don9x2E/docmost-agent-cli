@echo off
setlocal

cd /d "%~dp0"
title Docmost Agent Tools First Login

echo Docmost Agent Tools first-time setup
echo.
echo This creates a local .poc session cache for this Windows user.
echo Enter your Docmost ID/email and password in the terminal prompt.
echo Password is saved only in a Windows DPAPI(CurrentUser) encrypted cache.
echo Do not share the .poc folder.
echo.

set "PS_EXE=powershell"
where pwsh >nul 2>nul
if not errorlevel 1 set "PS_EXE=pwsh"

where %PS_EXE% >nul 2>nul
if errorlevel 1 (
  echo [ERROR] PowerShell was not found.
  echo.
  pause
  exit /b 1
)

where uvx >nul 2>nul
if errorlevel 1 (
  echo [ERROR] uvx was not found.
  echo Install uv first, then run this file again.
  echo.
  pause
  exit /b 1
)

if not exist ".\poc\Docmost-Agent.ps1" (
  echo [ERROR] .\poc\Docmost-Agent.ps1 was not found.
  echo Run this file from the extracted docmost-agent-tools folder.
  echo.
  pause
  exit /b 1
)

if /I "%~1"=="--check-only" (
  echo Check-only mode complete. Login was not attempted.
  exit /b 0
)

echo [1/2] Logging in to Docmost...
echo.
set "DOCMOST_PASSWORD="
"%PS_EXE%" -NoProfile -ExecutionPolicy Bypass -File ".\poc\Docmost-Agent.ps1" -Action SetupSession
if errorlevel 1 (
  echo.
  echo [ERROR] Login/session setup failed. Please review the message above and run this file again.
  echo.
  pause
  exit /b 1
)

echo.
echo [2/2] Checking session status...
"%PS_EXE%" -NoProfile -ExecutionPolicy Bypass -File ".\poc\Docmost-Agent.ps1" -Action Status -Json
if errorlevel 1 (
  echo.
  echo [ERROR] Session status check failed. Please review the message above.
  echo.
  pause
  exit /b 1
)

echo.
echo Done. You can now use Docmost Agent Tools from Codex or PowerShell.
echo.
pause
