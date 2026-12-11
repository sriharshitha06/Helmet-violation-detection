@echo off
echo Starting Smart Helmet Desktop App...
cd /d "%~dp0"
call .\.venv\Scripts\activate
python desktop_main.py
pause
