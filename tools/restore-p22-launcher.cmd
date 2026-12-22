@echo off
:: Phase 22: isolated settings launcher only; never run on an existing game install.
setlocal
python -I -B "%~dp0phase22_install_scope.py" restore "%~1" "%~2"
exit /b %errorlevel%
