@echo off
rem ============================================================
rem  KRITIKA local one-click launcher
rem  1) archive oversized logs
rem  2) repair option.xml if the client reset it to a stub
rem  3) start local server if 3332 idle
rem  4) match option.xml resolution to this desktop, force windowed
rem  5) start focus keeper + intro skipper, then the client
rem  6) retry once if the client died on D3D mode enumeration
rem  NOTE: do NOT use KritikaPatcher (official CDN, will fail offline).
rem ============================================================
cd /d "%~dp0"
if not exist logs_archive mkdir logs_archive
for %%A in (Client.ktest.log) do if %%~zA GTR 314572800 move /y "Client.ktest.log" "logs_archive\Client-old.log" >nul 2>nul
for %%A in (storage-ui.local.apl) do if %%~zA GTR 314572800 move /y "storage-ui.local.apl" "logs_archive\storage-ui-old.apl" >nul 2>nul
for %%A in (option.xml) do if %%~zA LSS 10000 copy /y "option.sm1.bak" "option.xml" >nul

call ser\start-server.cmd
if errorlevel 1 (
  echo Server startup failed. Read ser\server-source\logs.
  pause
  exit /b 1
)
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0set-resolution.ps1" >nul
start "" /min powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0focus-keep.ps1" -Seconds 3600
start "" /min powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0skip-intro.ps1" -First 80 -Second 150
start "" JFZR.exe --config systemconfig.xml
timeout /t 25 /nobreak >nul
tasklist /fi "imagename eq JFZR.exe" | findstr /i "JFZR.exe" >nul
if errorlevel 1 start "" JFZR.exe --config systemconfig.xml
exit /b 0
