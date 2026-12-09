@echo off
rem Starts the ESP8266 USB bridge. Usage: start_bridge.bat [COM port]  (default COM4)
rem Close Arduino Serial Monitor first - only one program can use the COM port.
cd /d "%~dp0"
set PORT=%1
if "%PORT%"=="" set PORT=COM4
python serial_bridge.py --port %PORT%
pause
