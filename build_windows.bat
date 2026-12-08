@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

if exist ".venv\Scripts\python.exe" (
    .venv\Scripts\python.exe build_windows.py
) else (
    py -3 build_windows.py
)
if errorlevel 1 (
    echo 打包失败。
    pause
    exit /b 1
)
echo 打包完成，产物位于 dist 目录。
pause
