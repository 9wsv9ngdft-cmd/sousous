@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo Pulse 2027 - surveillance : un scan par heure. Ferme la fenetre pour arreter.
:boucle
python run.py
timeout /t 3600 /nobreak >nul
goto boucle
