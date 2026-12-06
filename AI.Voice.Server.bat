@echo off
title AI.Voice — Локальный сервер
cd /d "C:\Users\Данил\Desktop\AI-Factory\d_voice_app"

:: Find Python
set PYTHON=
if exist ".venv\Scripts\python.exe" set PYTHON=.venv\Scripts\python.exe
if exist "..\.venv\Scripts\python.exe" if not defined PYTHON set PYTHON=..\.venv\Scripts\python.exe
if not defined PYTHON set PYTHON=python

echo =============================================
echo   AI.Voice — Локальный сервер
echo   Адрес: http://127.0.0.1:8000
echo   Работает без интернета!
echo =============================================
echo.
start "" "http://127.0.0.1:8000"
"%PYTHON%" -m uvicorn app.main:app --app-dir "C:\Users\Данил\Desktop\AI-Factory\d_voice_app\backend" --host 127.0.0.1 --port 8000 --log-level warning

pause