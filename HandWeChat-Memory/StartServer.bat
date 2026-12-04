@echo off
chcp 65001 >nul
cd /d %~dp0
python -m handwechat_memory --config config.json
pause
