@echo off
setlocal
REM ------------------------------------------------------------------------
REM  RAG-SLCM one-click start for Windows.
REM  First run: creates .venv, installs dependencies, creates .env.
REM  Later runs: starts the app and opens http://localhost:8000
REM ------------------------------------------------------------------------
cd /d "%~dp0"

if exist ".venv\Scripts\python.exe" goto :have_venv

REM ---- find Python (prefer the "py" launcher; skip the Microsoft Store stub)
set "PY="
py -3 --version >nul 2>nul && set "PY=py -3"
if not defined PY (python --version >nul 2>nul && set "PY=python")
if not defined PY (
  echo.
  echo  Python was not found. Install Python 3.10 - 3.13 from https://www.python.org/downloads/
  echo  and tick "Add python.exe to PATH" during installation. Then run start.bat again.
  echo.
  pause & exit /b 1
)
%PY% -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" || (
  echo  Python 3.10 or newer is required. You have:
  %PY% --version
  pause & exit /b 1
)
echo Creating virtual environment in .venv ...
%PY% -m venv .venv || (echo Could not create the virtual environment. & pause & exit /b 1)

:have_venv
set "VPY=.venv\Scripts\python.exe"

if exist ".venv\.installed" goto :have_deps
echo Installing dependencies (first run only, a few minutes) ...
"%VPY%" -m pip install --upgrade pip >nul
"%VPY%" -m pip install -r requirements.txt
if errorlevel 1 (
  echo.
  echo  Full install failed - retrying without the embedding model library.
  echo  The app will use keyword search only. See README, "Troubleshooting".
  echo.
  "%VPY%" -m pip install -r requirements-core.txt || (echo Dependency install failed. See the errors above. & pause & exit /b 1)
)
echo ok> ".venv\.installed"

:have_deps
if not exist ".env" (
  copy ".env.example" ".env" >nul
  echo.
  echo  Created .env. Open it in Notepad and paste your key after LLM_API_KEY=
  echo  ^(or set LLM_PROVIDER=mock to try the app offline^), then run start.bat again.
  echo.
  start "" notepad ".env"
  pause & exit /b 0
)

"%VPY%" run.py --open
pause
