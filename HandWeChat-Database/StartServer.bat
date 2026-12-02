@echo off
chcp 65001 >nul
cd /d %~dp0
python -m handwechat_database --config config.json
pause
