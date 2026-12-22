@echo off
:: Phase 22: isolated settings launcher only; never run on an existing game install.
setlocal
if /I "%~1"=="preview" goto run
if /I "%~1"=="install" goto run
exit /b 2
:run
python -I -B "%~dp0phase22_install_scope.py" "%~1" "%~2" "%~3"
exit /b %errorlevel%
