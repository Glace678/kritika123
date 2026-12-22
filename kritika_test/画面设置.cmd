:: [Role] Open the native Kritika graphics, FPS and 5-channel audio settings window.
:: [Entry] Double-click from game root; forwards --settings to KritikaLauncher.exe.
:: [Invariant] Pure ASCII CRLF batch; makes no direct XML writes and leaves gameplay unchanged.
:: [Verify] Run on Win11 and check that Save/Cancel preserves option.xml cleanly.
@echo off
setlocal
if not exist "%~dp0KritikaLauncher.exe" (
  echo Build KritikaLauncher.exe with tools\build-native-launcher.ps1 first.
  exit /b 1
)
start "" "%~dp0KritikaLauncher.exe" --settings
