@echo off
setlocal EnableExtensions EnableDelayedExpansion
chcp 65001 >nul 2>&1
title 五子棋连线引擎 - Gomoku Connector

cd /d "%~dp0"

echo ========================================================
echo          五子棋连线引擎 (Gomoku Connector)
echo ========================================================
echo.

:: 1. 自动检测 Python 3 解释器（优先使用项目内虚拟环境）
set "PYTHON_CMD="

if exist "%~dp0.venv\Scripts\python.exe" (
    set "PYTHON_CMD="%~dp0.venv\Scripts\python.exe""
) else if exist "%~dp0venv\Scripts\python.exe" (
    set "PYTHON_CMD="%~dp0venv\Scripts\python.exe""
)

if not defined PYTHON_CMD (
    where python >nul 2>&1
    if !errorlevel! equ 0 (
        python -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 9) else 1)" >nul 2>&1
        if !errorlevel! equ 0 set "PYTHON_CMD=python"
    )
)

if not defined PYTHON_CMD (
    where py >nul 2>&1
    if !errorlevel! equ 0 (
        py -3 -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 9) else 1)" >nul 2>&1
        if !errorlevel! equ 0 set "PYTHON_CMD=py -3"
    )
)

if not defined PYTHON_CMD (
    where python3 >nul 2>&1
    if !errorlevel! equ 0 (
        python3 -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 9) else 1)" >nul 2>&1
        if !errorlevel! equ 0 set "PYTHON_CMD=python3"
    )
)

if not defined PYTHON_CMD (
    echo [错误] 未检测到可用的 Python 3.9+ 环境！
    echo 请先安装 Python 3（推荐 3.10+），并在安装界面勾选 "Add Python to PATH"：
    echo   https://www.python.org/downloads/
    echo.
    pause
    exit /b 1
)

for /f "delims=" %%V in ('!PYTHON_CMD! --version 2^>^&1') do set "PY_VER=%%V"
echo [信息] 使用解释器: !PY_VER!

:: 2. 检查核心运行依赖
!PYTHON_CMD! -c "import cv2, numpy, PIL, mss, pyautogui, pynput, tkinter" >nul 2>&1
if !errorlevel! neq 0 (
    echo.
    echo [提示] 检测到缺少部分依赖库（来自 requirements.txt）。
    set "INSTALL_CHOICE=Y"
    set /p "INSTALL_CHOICE=是否立即自动安装 requirements.txt 依赖？[Y/n]: "
    if /i "!INSTALL_CHOICE!"=="Y" (
        echo [信息] 正在安装依赖，请稍候...
        !PYTHON_CMD! -m pip install -r "%~dp0requirements.txt"
        if !errorlevel! neq 0 (
            echo.
            echo [提示] 默认源安装失败，尝试使用清华镜像源重试...
            !PYTHON_CMD! -m pip install -r "%~dp0requirements.txt" -i https://pypi.tuna.tsinghua.edu.cn/simple
            if !errorlevel! neq 0 (
                echo.
                echo [错误] 依赖安装失败，请手动执行以下命令排查：
                echo   !PYTHON_CMD! -m pip install -r requirements.txt
                echo.
                pause
                exit /b 1
            )
        )
        echo [信息] 依赖安装完成！
    ) else (
        echo [警告] 已跳过依赖安装，若缺少关键库可能导致程序无法启动。
    )
)

:: 3. 启动主程序
if not exist "%~dp0main.py" (
    echo [错误] 未找到主入口文件 main.py，请检查项目文件是否完整。
    pause
    exit /b 1
)

echo.
echo [信息] 正在启动五子棋连线引擎主界面...
echo [提示] 快捷键：F8 单次扫描 ^| F9 开始/停止连线 ^| F10 切换自动/辅助 ^| 鼠标移至屏幕左上角急停
echo.

!PYTHON_CMD! "%~dp0main.py" %*
set "EXIT_CODE=!errorlevel!"

if !EXIT_CODE! neq 0 (
    echo.
    echo [错误] 程序异常退出（退出码: !EXIT_CODE!），请查看上方报错信息。
    pause
    exit /b !EXIT_CODE!
)

endlocal
exit /b 0
