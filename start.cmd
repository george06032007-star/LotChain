@echo off
setlocal
cd /d "%~dp0"
chcp 65001 >nul
set "PYTHONUTF8=1"
if not exist ".venv\Scripts\python.exe" (
    py -3.12 -V >nul 2>nul
    if errorlevel 1 (
        python -m venv .venv
    ) else (
        py -3.12 -m venv .venv
    )
    if errorlevel 1 goto failed
)
".venv\Scripts\python.exe" -c "import flask, waitress, cryptography" >nul 2>nul
if errorlevel 1 (
    ".venv\Scripts\python.exe" -m pip install --no-index --find-links wheels -r requirements.txt
    if errorlevel 1 goto failed
)
".venv\Scripts\python.exe" app.py --browser %*
if errorlevel 1 goto failed
exit /b 0

:failed
echo.
echo Ошибка запуска LotChain. Проверьте установку Python 3.12 x64 и сообщение выше.
pause
exit /b 1
