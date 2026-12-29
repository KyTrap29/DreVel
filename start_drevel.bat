@echo off
REM DreVel (Dream traVel) — One-Click Launcher for Windows
REM Automatically creates .venv, installs dependencies on first run, and opens the Web UI.
REM Optional arguments:
REM   start_drevel.bat tui      -> starts Terminal UI (TUI)
REM   start_drevel.bat setup    -> runs interactive Setup Wizard
REM   start_drevel.bat doctor   -> checks service health

setlocal enabledelayedexpansion
cd /d "%~dp0"

set "VENV_DIR=%~dp0.venv"
set "STAMP_FILE=%VENV_DIR%\.drevel_installed"

echo =========================================
echo   DreVel (Dream traVel) -- Local Launcher
echo =========================================

if not exist "%STAMP_FILE%" (
    where uv >nul 2>nul
    if !errorlevel! equ 0 (
        echo [1/2] Creating virtual environment with uv...
        uv venv -p 3.12 "%VENV_DIR%" || uv venv "%VENV_DIR%"
        if !errorlevel! neq 0 goto :fail
        echo [2/2] Installing DreVel dependencies...
        set "VIRTUAL_ENV=%VENV_DIR%"
        uv pip install -e ".[web,gcal]"
        if !errorlevel! neq 0 goto :fail
        type nul > "%STAMP_FILE%"
    ) else (
        set "PY_CMD="
        where py >nul 2>nul
        if !errorlevel! equ 0 (
            py -3.12 -c "import sys; raise SystemExit(0 if sys.version_info >= (3,12) else 1)" >nul 2>nul && set "PY_CMD=py -3.12"
            if "!PY_CMD!"=="" py -3 -c "import sys; raise SystemExit(0 if sys.version_info >= (3,12) else 1)" >nul 2>nul && set "PY_CMD=py -3"
        )
        if "!PY_CMD!"=="" (
            where python >nul 2>nul
            if !errorlevel! equ 0 (
                python -c "import sys; raise SystemExit(0 if sys.version_info >= (3,12) else 1)" >nul 2>nul && set "PY_CMD=python"
            )
        )
        if "!PY_CMD!"=="" (
            echo ERROR: Python 3.12 or newer is required.
            echo Download Python 3.12+ from https://www.python.org/downloads/
            echo ^(Make sure to check "Add Python to PATH" during installation.^)
            pause
            exit /b 1
        )
        echo [1/2] Creating virtual environment with !PY_CMD!...
        !PY_CMD! -m venv "%VENV_DIR%"
        if !errorlevel! neq 0 goto :fail
        echo [2/2] Installing DreVel dependencies...
        "%VENV_DIR%\Scripts\python.exe" -m pip install --upgrade pip
        "%VENV_DIR%\Scripts\python.exe" -m pip install -e ".[web,gcal]"
        if !errorlevel! neq 0 goto :fail
        type nul > "%STAMP_FILE%"
    )
)

if "%~1"=="" (
    echo Starting DreVel Web UI on http://127.0.0.1:8765 ...
    echo ^(Configure your API keys anytime in Settings -- stored locally in %%APPDATA%%\DreVel\^)
    "%VENV_DIR%\Scripts\drevel.exe" web --open
) else (
    "%VENV_DIR%\Scripts\drevel.exe" %*
)
exit /b %errorlevel%

:fail
echo.
echo Setup failed. Please verify Python 3.12+ and internet connection, then try again.
pause
exit /b 1
