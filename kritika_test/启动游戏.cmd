@echo off
setlocal
cd /d "%~dp0"
if /I "%~1"=="-Preflight" goto legacy
if /I "%~1"=="-AssistIntro" goto legacy
if /I "%~1"=="-KeepFocus" goto legacy
if /I "%~1"=="-TimeoutSeconds" goto legacy
if exist "%~dp0KritikaLauncher.exe" (
  start "" "%~dp0KritikaLauncher.exe" %*
  exit /b 0
)
if not "%~1"=="" (
  echo Build KritikaLauncher.exe with tools\build-native-launcher.ps1 first.
  exit /b 1
)
:legacy
powershell.exe -NoProfile -File "%~dp0start-local-game.ps1" %*
set "rc=%errorlevel%"
if not "%rc%"=="0" pause
exit /b %rc%
