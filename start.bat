@echo off
rem Windows: double-click
cd /d "%~dp0"
if not exist .venv python -m venv .venv
.venv\Scripts\python -c "import sys; sys.exit(sys.version_info < (3, 11))" || (echo Install Python 3.11 or newer from python.org & pause & exit /b 1)
.venv\Scripts\python -m pip install -q -r requirements.txt
set MODE=%1
if "%MODE%"=="" set MODE=scan
.venv\Scripts\python main.py %MODE% %2
pause
