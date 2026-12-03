@echo off
setlocal
cd /d "%~dp0"

set "VENV_PY=.venv\Scripts\python.exe"
set "SDK_WHEEL="

set "NEED_INSTALL="
if exist "%VENV_PY%" (
    "%VENV_PY%" -c "import handwechat_gateway_sdk, httpx; from handwechat_gateway_sdk import BotReply" >nul 2>nul
    if not errorlevel 1 goto run
    set "NEED_INSTALL=1"
)

if not exist "%VENV_PY%" (
    echo [1/3] Creating virtual environment...
    set "PYTHON=python"
    py -3.11 --version >nul 2>nul
    if not errorlevel 1 set "PYTHON=py -3.11"
    %PYTHON% --version >nul 2>nul
    if errorlevel 1 (
        echo Python 3.11 was not found. Install Python 3.11 and add it to PATH.
        goto fail
    )
    %PYTHON% -m venv .venv
    if errorlevel 1 (
        echo Failed to create .venv.
        goto fail
    )
    set "NEED_INSTALL=1"
)

if not defined NEED_INSTALL goto run

echo [2/3] Installing dependencies...
for %%F in ("..\HandWeChat\dist\sdk\handwechat_gateway_sdk-*.whl") do set "SDK_WHEEL=%%~fF"
if not exist "%SDK_WHEEL%" set "SDK_WHEEL="
if not defined SDK_WHEEL (
    for %%F in ("wheels\handwechat_gateway_sdk-*.whl") do set "SDK_WHEEL=%%~fF"
)
if not exist "%SDK_WHEEL%" set "SDK_WHEEL="
if not defined SDK_WHEEL (
    echo Gateway SDK wheel was not found.
    echo Put handwechat_gateway_sdk-*.whl in .\wheels\ or build it in ..\HandWeChat\dist\sdk\.
    goto fail
)
"%VENV_PY%" -m pip install --upgrade pip
if errorlevel 1 goto fail
"%VENV_PY%" -m pip install "%SDK_WHEEL%" -r requirements.txt
if errorlevel 1 goto fail

:run
if not exist "config.json" (
    echo config.json was not found. Copy config.example.json and fill in the gateway token and API key.
    goto fail
)
echo Starting llm-chat...
"%VENV_PY%" -m handwechat_llm --config config.json
set "CODE=%ERRORLEVEL%"
echo.
echo llm-chat exited with code %CODE%.
pause
exit /b %CODE%

:fail
echo.
echo Startup failed.
pause
exit /b 1
