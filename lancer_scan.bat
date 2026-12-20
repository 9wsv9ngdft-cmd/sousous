@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo Pulse 2027 - scan reel
python run.py
if errorlevel 1 pause & exit /b
start "" http://localhost:8000
python -m http.server 8000 --directory docs
