@echo off
setlocal enabledelayedexpansion
cd /d "%~dp0"

echo ==================================================
echo   Market Lens - eBay USA Home ^& Kitchen SaaS
echo ==================================================

set "PY_EXE="
if exist ".venv\Scripts\python.exe" (
    set "PY_EXE=.venv\Scripts\python.exe"
    goto :have_venv
)

where python >nul 2>nul
if %errorlevel%==0 (
    python -c "import sys; assert sys.version_info >= (3, 10)" >nul 2>nul
    if !errorlevel!==0 (
        set "SYS_PY=python"
        goto :create_venv
    )
)

if exist "%LOCALAPPDATA%\Programs\Python\Python311\python.exe" (
    set "SYS_PY=%LOCALAPPDATA%\Programs\Python\Python311\python.exe"
    goto :create_venv
)

if exist "%LOCALAPPDATA%\Programs\Python\Python311-pkg\tools\python.exe" (
    set "SYS_PY=%LOCALAPPDATA%\Programs\Python\Python311-pkg\tools\python.exe"
    goto :create_venv
)

if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" (
    set "SYS_PY=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
    goto :create_venv
)

echo [ERROR] Python 3.10+ was not found on this PC.
echo Please install Python 3.11 from https://www.python.org/downloads/ and re-run run.bat.
pause
exit /b 1

:create_venv
echo [1/3] Creating virtual environment in .venv ...
"%SYS_PY%" -m venv .venv
if %errorlevel% neq 0 (
    echo [ERROR] Failed to create .venv
    pause
    exit /b 1
)
set "PY_EXE=.venv\Scripts\python.exe"
echo [2/3] Installing Python dependencies...
"%PY_EXE%" -m pip install --upgrade pip
"%PY_EXE%" -m pip install -r requirements.txt
if %errorlevel% neq 0 (
    echo [ERROR] Failed to install dependencies from requirements.txt
    pause
    exit /b 1
)

:have_venv
if not exist ".env" (
    echo [3/3] Creating .env from .env.example with a fresh JWT secret...
    "%PY_EXE%" -c "import secrets, pathlib; t = pathlib.Path('.env.example').read_text(encoding='utf-8'); t = t.replace('REPLACE_WITH_64_CHAR_RANDOM_HEX_SECRET', secrets.token_hex(32)); pathlib.Path('.env').write_text(t, encoding='utf-8')"
)

echo.
echo Starting Market Lens server on http://127.0.0.1:8000 ...
echo Press Ctrl+C to stop the server.
echo.
start "" "http://127.0.0.1:8000"
"%PY_EXE%" -m uvicorn backend.main:app --host 127.0.0.1 --port 8000 --reload
