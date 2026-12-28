@echo off
setlocal EnableExtensions EnableDelayedExpansion
chcp 65001 >nul 2>&1
title 五子棋本地模拟测试棋盘 - Test Board

cd /d "%~dp0"

echo ========================================================
echo          五子棋本地模拟测试棋盘 (Test Board)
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

:: 2. 检查依赖（测试棋盘依赖 Tkinter；顺带提醒是否安装 requirements.txt 供主连线器使用）
!PYTHON_CMD! -c "import tkinter" >nul 2>&1
if !errorlevel! neq 0 (
    echo [错误] 当前 Python 环境缺少 tkinter 模块，请重新安装官方 Python 并勾选 tcl/tk 组件。
    pause
    exit /b 1
)

if exist "%~dp0requirements.txt" (
    !PYTHON_CMD! -c "import cv2, numpy, PIL, mss, pyautogui, pynput" >nul 2>&1
    if !errorlevel! neq 0 (
        echo.
        echo [提示] 检测到尚未安装 requirements.txt 中的全部依赖。
        echo        测试棋盘本身可直接运行，但配合主连线器使用时需要安装这些依赖。
        set "INSTALL_CHOICE=Y"
        set /p "INSTALL_CHOICE=是否顺便安装 requirements.txt 依赖？[Y/n]: "
        if /i "!INSTALL_CHOICE!"=="Y" (
            echo [信息] 正在安装依赖，请稍候...
            !PYTHON_CMD! -m pip install -r "%~dp0requirements.txt"
            if !errorlevel! neq 0 (
                echo [提示] 默认源安装失败，尝试使用清华镜像源重试...
                !PYTHON_CMD! -m pip install -r "%~dp0requirements.txt" -i https://pypi.tuna.tsinghua.edu.cn/simple
            )
        )
    )
)

:: 3. 启动本地模拟测试棋盘（支持透传 --skin wood|green|dark 等参数）
if not exist "%~dp0test_board.py" (
    echo [错误] 未找到 test_board.py，请检查项目文件是否完整。
    pause
    exit /b 1
)

echo.
echo [信息] 正在启动本地模拟测试棋盘...
echo [提示] 可通过命令行指定皮肤，例如：start_test_board.bat --skin dark
echo.

!PYTHON_CMD! "%~dp0test_board.py" %*
set "EXIT_CODE=!errorlevel!"

if !EXIT_CODE! neq 0 (
    echo.
    echo [错误] 测试棋盘异常退出（退出码: !EXIT_CODE!），请查看上方报错信息。
    pause
    exit /b !EXIT_CODE!
)

endlocal
exit /b 0
