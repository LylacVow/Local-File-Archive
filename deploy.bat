@echo off
chcp 65001 >nul 2>&1
cd /d "%~dp0"

echo.
echo  ╔══════════════════════════════════════════╗
echo  ║     Local File Archive  一键部署         ║
echo  ╚══════════════════════════════════════════╝
echo.

:: ── 1. 检查 Python ──
where python >nul 2>&1
if %errorlevel% neq 0 (
    echo  [错误] 未找到 Python，请先安装 Python 3.9+
    echo  下载：https://www.python.org/downloads/
    echo.
    pause
    exit /b 1
)

for /f "tokens=2 delims= " %%v in ('python --version 2^>^&1') do set PYVER=%%v
echo  [✓] Python %PYVER%

:: ── 2. 创建虚拟环境 ──
if exist "venv\Scripts\activate.bat" (
    echo  [✓] 虚拟环境已存在
) else (
    echo  [*] 创建虚拟环境...
    python -m venv venv
    if %errorlevel% neq 0 (
        echo  [错误] 创建虚拟环境失败
        pause
        exit /b 1
    )
    echo  [✓] 虚拟环境已创建
)

:: ── 3. 激活虚拟环境 ──
call venv\Scripts\activate.bat

:: ── 4. 安装依赖 ──
echo  [*] 安装依赖...
pip install -r requirements.txt -q
if %errorlevel% neq 0 (
    echo  [警告] 部分依赖安装失败，尝试继续...
) else (
    echo  [✓] 依赖安装完成
)

:: ── 5. 生成配置文件 ──
if exist "config\settings.yaml" (
    echo  [✓] 配置文件已存在，跳过
) else (
    if exist "config\settings.yaml.example" (
        copy "config\settings.yaml.example" "config\settings.yaml" >nul
        echo  [✓] 已从模板生成 config/settings.yaml
        echo.
        echo  ⚠️  请编辑 config/settings.yaml 设置你的源目录和输出目录！
    ) else (
        echo  [警告] 未找到配置模板 config/settings.yaml.example
    )
)

:: ── 6. 创建日志目录 ──
if not exist "logs" mkdir logs

:: ── 7. 检查 Ollama ──
echo.
where ollama >nul 2>&1
if %errorlevel% neq 0 (
    echo  [!] 未检测到 Ollama
    echo      请安装：https://ollama.com
    echo      安装后运行：ollama pull qwen3-vl:8b
) else (
    echo  [✓] Ollama 已安装
    ollama list 2>nul | findstr "qwen3-vl:8b" >nul
    if %errorlevel% neq 0 (
        echo  [!] 推荐模型 qwen3-vl:8b 未安装
        echo      运行以下命令安装：
        echo        ollama pull qwen3-vl:8b
    ) else (
        echo  [✓] qwen3-vl:8b 模型就绪
    )
)

:: ── 8. 完成 ──
echo.
echo  ══════════════════════════════════════════
echo   部署完成！
echo.
echo   启动 GUI：双击 启动.bat
echo   或运行：  python main.py
echo   CLI模式：python cli.py check
echo  ══════════════════════════════════════════
echo.

:: 更新启动脚本使其使用虚拟环境
if not exist "启动.bat" goto :done
findstr /c:"venv" "启动.bat" >nul 2>&1
if %errorlevel% equ 0 goto :done

:: 备份并创建带 venv 的启动脚本
echo  [*] 更新启动脚本以使用虚拟环境...
(
echo @echo off
echo chcp 65001 ^>nul 2^>^&1
echo cd /d "%%~dp0"
echo if not exist "logs" mkdir logs
echo.
echo if exist "venv\Scripts\pythonw.exe" ^(
echo     start "" "venv\Scripts\pythonw.exe" main.py
echo     exit /b
echo ^)
echo if exist "venv\Scripts\python.exe" ^(
echo     start "" "venv\Scripts\python.exe" main.py
echo     exit /b
echo ^)
echo.
echo where pythonw ^>nul 2^>^&1
echo if %%errorlevel%% equ 0 ^(
echo     start "" pythonw main.py
echo     exit /b
echo ^)
echo python main.py
echo if %%errorlevel%% neq 0 ^(
echo     echo.
echo     echo  [错误] Local File Archive 启动失败
echo     pause
echo ^)
) > "启动.bat"
echo  [✓] 启动脚本已更新

:done
echo.
pause
