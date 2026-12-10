@echo off
setlocal
cd /d "%~dp0" || exit /b 1
call "ser\stop-server.cmd"
set "rc=%errorlevel%"
if not "%rc%"=="0" echo Server shutdown failed with exit code %rc%. 1>&2
pause
exit /b %rc%
