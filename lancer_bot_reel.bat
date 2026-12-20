@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo Pulse 2027 - bot en ARGENT REEL sur ton compte Bitvavo.
echo Arret : Ctrl+C dans cette fenetre (la position ouverte est revendue).
start "Pulse - appli" /min python -m http.server 8000 --directory docs
timeout /t 2 /nobreak >nul
start "" http://localhost:8000/#bot
python bot.py --reel %*
pause
