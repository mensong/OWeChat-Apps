@echo off
chcp 65001 >nul
cd /d %~dp0
python -m owechat_memory --config config.json
pause
