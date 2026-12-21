@echo off
setlocal
rem Export a single diagnostic 8K photograph; see kritika_ctl.py studio-still.
rem The exporter returns failure on any I/O or render error.
set "REPO_ROOT=%~dp0.."
python -B "%REPO_ROOT%\tools\kritika_ctl.py" studio-still --directory "%REPO_ROOT%\..\releases\phase14\studio_photos"
exit /b %ERRORLEVEL%
