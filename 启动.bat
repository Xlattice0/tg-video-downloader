@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo [TG视频下载 v2] 首次运行，正在创建虚拟环境...
    where py >nul 2>nul
    if %errorlevel%==0 (
        py -3 -m venv .venv
    ) else (
        python -m venv .venv
    )
    if errorlevel 1 (
        echo 未检测到 Python 3.10+，请先安装官方 Python 并勾选 Add to PATH。
        pause
        exit /b 1
    )
    echo [TG视频下载 v2] 正在安装依赖，请稍候...
    .venv\Scripts\python.exe -m pip install --upgrade pip
    .venv\Scripts\python.exe -m pip install -r requirements.txt
    if errorlevel 1 (
        echo 依赖安装失败，请检查网络连接后重试。
        pause
        exit /b 1
    )
)

start "" ".venv\Scripts\pythonw.exe" "%~dp0run.py"
