@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo Pulse 2027 - bot court terme (simulation par defaut). Arret : Ctrl+C dans cette fenetre.
start "Pulse - appli" /min python -m http.server 8000 --directory docs
timeout /t 2 /nobreak >nul
start "" http://localhost:8000/#bot
python bot.py %*
pause
