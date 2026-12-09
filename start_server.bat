@echo off
rem Starts the dashboard server. It asks for an OpenRouter key if none is saved,
rem then opens http://localhost:5000 in the browser.
cd /d "%~dp0"
python app.py
pause
