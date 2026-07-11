@echo off
setlocal

cd /d "%~dp0"

echo [1/5] Python executable check...
where py >nul 2>&1
if %errorlevel%==0 (
  set "PY_CMD=py -3"
) else (
  where python >nul 2>&1
  if %errorlevel%==0 (
    set "PY_CMD=python"
  ) else (
    echo Python was not found. Install Python 3 first.
    exit /b 1
  )
)

echo [2/5] Create virtual environment (.venv)...
if not exist ".venv\Scripts\python.exe" (
  %PY_CMD% -m venv .venv
  if errorlevel 1 (
    echo Failed to create virtual environment.
    exit /b 1
  )
) else (
  echo Virtual environment already exists. Skipping creation.
)

echo [3/5] Activate virtual environment...
call ".venv\Scripts\activate.bat"
if errorlevel 1 (
  echo Failed to activate virtual environment.
  exit /b 1
)

echo [4/5] Install required packages...
python -m pip install --upgrade pip
if errorlevel 1 (
  echo Failed to upgrade pip.
  exit /b 1
)

python -m pip install -r requirements.txt
if errorlevel 1 (
  echo Failed to install requirements.
  exit /b 1
)

echo [5/5] Install Playwright Chromium...
python -m playwright install chromium
if errorlevel 1 (
  echo Failed to install Playwright Chromium.
  exit /b 1
)

echo.
echo Setup completed successfully.
echo Next: run run.bat to start the app.
exit /b 0
