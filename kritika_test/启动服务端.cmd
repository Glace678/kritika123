@echo off
cd /d "%~dp0"
call ser\start-server.cmd
echo.
echo Logs: ser\server-source\logs\server.log
pause
