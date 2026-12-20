@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo Pulse 2027 - surveillance : un scan toutes les 15 minutes. Ferme la fenetre pour arreter.
:boucle
python run.py
timeout /t 900 /nobreak >nul
goto boucle
