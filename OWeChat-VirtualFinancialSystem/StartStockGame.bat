@echo off
chcp 65001 >nul
cd /d %~dp0
.venv\Scripts\python.exe -m stock_game --config config.json
pause
