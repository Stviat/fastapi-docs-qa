@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo Please run setup.cmd first.
    pause
    exit /b 1
)
".venv\Scripts\python.exe" -B -m adaptive_qa %*
if errorlevel 1 (
    pause
    exit /b 1
)
