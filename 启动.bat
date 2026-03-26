@echo off
chcp 65001 >nul 2>&1
cd /d "%~dp0"

:: 确保 logs 目录存在
if not exist "logs" mkdir logs

:: 优先使用 pythonw（无 CMD 窗口）
where pythonw >nul 2>&1
if %errorlevel% equ 0 (
    start "" pythonw main.py
    exit /b
)

:: pythonw 不可用，回退到 python（有 CMD 窗口）
where python >nul 2>&1
if %errorlevel% neq 0 (
    echo.
    echo  [错误] 未找到 Python，请先安装 Python 3.10+
    echo  下载地址：https://www.python.org/downloads/
    echo.
    pause
    exit /b 1
)

python main.py
if %errorlevel% neq 0 (
    echo.
    echo  [错误] Local File Archive 启动失败，请检查上方错误信息。
    echo  也可尝试运行：python main.py 查看详细日志。
    echo.
    pause
)
