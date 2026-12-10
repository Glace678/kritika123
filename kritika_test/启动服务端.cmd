@echo off
setlocal
cd /d "%~dp0" || exit /b 1
call "ser\start-server.cmd"
set "rc=%errorlevel%"
if "%rc%"=="0" (
  echo Logs: ser\server-source\logs\server.log
) else (
  echo Server startup failed with exit code %rc%. 1>&2
)
pause
exit /b %rc%
