@echo off
setlocal
cd /d "%~dp0\..\ser\server-source"
echo ========================================================================
echo   Kritika Private Server - Live GM Control + FairPlay Enforce + 23 Water Maps
echo ========================================================================
echo   GM Control Plane: http://127.0.0.1:28080/  (Open KritikaGM.exe or browser)
echo   One-time admin password will be printed below. Keep it private.
echo ========================================================================
powershell -NoProfile -ExecutionPolicy Bypass -File ".\manage-server.ps1" -Action Start -Phase9 -Guard -Aoi -CheckDamage -AdminPort 28080 -AdminWrite -FairPlayEnforce -NavFile "..\data\water_zones_nav.json"
echo.
pause
