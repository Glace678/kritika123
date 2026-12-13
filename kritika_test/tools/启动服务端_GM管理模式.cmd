@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0\..\ser\server-source"
echo ========================================================================
echo   《疾风之刃》自建社区服 · GM 实时管理 + 公平性自动处置 + 23 图水域导航
echo ========================================================================
echo   GM 管理端端口: http://127.0.0.1:28080/  (可双击桌面端 疾风之刃GM管理端.lnk 或浏览器打开)
echo   下方将打印本次启动随机生成的一次性管理员口令（admin），请勿泄露！
echo ========================================================================
powershell -NoProfile -ExecutionPolicy Bypass -File ".\manage-server.ps1" -Action Start -Phase9 -Guard -Aoi -CheckDamage -AdminPort 28080 -AdminWrite -FairPlayEnforce -NavFile "..\data\water_zones_nav.json"
echo.
pause
