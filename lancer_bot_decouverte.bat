@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo Pulse 2027 - bot en simulation DECOUVERTE (argent fictif, plus actif pour voir des trades)
echo Arret : Ctrl+C dans cette fenetre.
start "Pulse - appli" /min python -m http.server 8000 --directory docs
timeout /t 2 /nobreak >nul
start "" http://localhost:8000/#bot
python bot.py --decouverte --duree 15 %*
pause
