# AI.Voice Desktop (Windows)

Легкая обёртка на **pywebview**:

- без `VOICEAI_APP_URL` — запускает встроенный FastAPI-бэкенд на `127.0.0.1:8765`
  и открывает его в нативном окне (SQLite и `.env` лежат в `%APPDATA%\VoiceAI`);
- с `VOICEAI_APP_URL=https://...` — открывает облачный AI.Voice (рекомендуется
  для работы 24/7 без ноутбука).

## Сборка

```cmd
cd d_voice_app\desktop_win
build_exe.cmd
```

Готовый файл: `d_voice_app\downloads\VoiceAI.exe`.

Скрипт сам установит `pywebview` и `pyinstaller` в текущий venv. Для облачной
сборки задайте переменную перед запуском:

```cmd
set VOICEAI_APP_URL=https://voiceai-api.onrender.com
build_exe.cmd
```
