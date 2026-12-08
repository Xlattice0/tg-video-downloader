@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

if exist ".venv\Scripts\python.exe" (
    .venv\Scripts\python.exe build_installer.py
) else (
    py -3 build_installer.py
)
if errorlevel 1 (
    echo 生成安装包失败。
    pause
    exit /b 1
)
echo 安装包已生成在 dist 目录。
pause
