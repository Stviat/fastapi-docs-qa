@echo off
cd /d "%~dp0"
python -c "import sys; assert (3,11) <= sys.version_info[:2] <= (3,12), 'Use Python 3.11 or 3.12'"
if errorlevel 1 goto fail
if not exist ".venv\Scripts\python.exe" python -m venv .venv
if errorlevel 1 goto fail
".venv\Scripts\python.exe" -m pip install torch==2.6.0 --index-url https://download.pytorch.org/whl/cpu
if errorlevel 1 goto fail
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto fail
".venv\Scripts\python.exe" prepare_models.py
if errorlevel 1 goto fail
echo Ready. Run configure.cmd for your API Key, then start.cmd.
pause
exit /b 0
:fail
echo Setup failed. Check the error above; rerun setup.cmd after resolving it.
pause
exit /b 1
