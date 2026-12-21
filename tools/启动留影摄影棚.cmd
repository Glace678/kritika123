@echo off
rem 【模块职责】Windows 一键启动《疾风之刃》8K 留影摄影棚与机位校验工具。
rem 【上游入口与下游输出】读取当前仓库 zenith/optics 工具链，将合成留影输出至用户指定目录。
rem 【线程模型与不变量】只读运行，绝不修改游戏客户端本体或线上存档。
rem 【安全修改指南（供人类与轻量 AI 阅读）】仅传递安全本地路径，禁止自动提权。
setlocal
set "SCRIPT_DIR=%~dp0"
set "REPO_ROOT=%SCRIPT_DIR%.."
set "OUT_DIR=%REPO_ROOT%\..\releases\phase14\studio_photos"
if not exist "%OUT_DIR%" mkdir "%OUT_DIR%"
echo [Zenith 留影摄影棚] 正在检查本机 Python 与光学渲染模块...
python -B "%REPO_ROOT%\tools\test_zenith_studio_camera.py"
if errorlevel 1 (
    echo [Zenith 留影摄影棚] 机位自检失败，请确认 Python 3 与 numpy 已安装。
    pause
    exit /b 1
)
echo [Zenith 留影摄影棚] 机位自检通过，正在导出留影样例至 %OUT_DIR% ...
python -B "%REPO_ROOT%\tools\test_zenith_tiled_photo.py" --work "%OUT_DIR%\verify_run"
echo [Zenith 留影摄影棚] 完成！输出目录：%OUT_DIR%
endlocal
