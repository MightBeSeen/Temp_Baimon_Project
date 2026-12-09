@echo off
rem Light installer: checks for Python, then installs the packages in requirements.txt.
cd /d "%~dp0"

python --version >nul 2>&1
if errorlevel 1 (
    echo Python is not installed.
    echo Download it from https://www.python.org/downloads/
    echo During install, tick "Add python.exe to PATH", then run install.bat again.
    pause
    exit /b 1
)

python -m pip install -r requirements.txt
if errorlevel 1 (
    echo Package install failed. Check your internet connection and try again.
    pause
    exit /b 1
)

echo.
echo Install complete. Start the dashboard with start_server.bat
pause
