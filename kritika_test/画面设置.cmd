@echo off
setlocal
if not exist "%~dp0KritikaLauncher.exe" (
  echo Build KritikaLauncher.exe with tools\build-native-launcher.ps1 first.
  exit /b 1
)
start "" "%~dp0KritikaLauncher.exe" --settings
