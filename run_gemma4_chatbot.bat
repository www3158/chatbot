@echo off
cd /d "%~dp0"
set CHAT_MODEL=gemma4:e4b
python app.py
pause
