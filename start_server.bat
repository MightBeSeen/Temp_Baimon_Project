@echo off
rem Starts the Flask dashboard server and opens it in the browser.
cd /d "%~dp0"
start "" http://localhost:5000
python app.py
pause
