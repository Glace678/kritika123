@echo off
setlocal
cd /d "%~dp0"
powershell.exe -NoProfile -File "%~dp0start-local-game.ps1" %*
set "rc=%errorlevel%"
if not "%rc%"=="0" pause
exit /b %rc%
