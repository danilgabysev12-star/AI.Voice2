# AI.Voice: облако 24/7, Windows и Android

Клиент — один PWA. Бэкенд можно держать локально или в облаке; приложение
работает независимо от ноутбука, если указывает на облачный HTTPS-адрес.

## 1. PostgreSQL + облако (Render / Railway + Neon)

### Neon.tech (бесплатный PostgreSQL)

1. Создайте проект на <https://neon.tech>.
2. Скопируйте connection string вида
   `postgresql://user:pass@ep-xxx.eu-central-1.aws.neon.tech/voiceai?sslmode=require`.
3. Добавьте его в `.env` как `DATABASE_URL`. Если переменная пуста — AI.Voice
   автоматически работает на локальном SQLite.

Схема создаётся автоматически при первом старте; аккаунты, заказы СБП и
подписки сохраняются в PostgreSQL.

### Render (Blueprint)

В репозитории уже есть `render.yaml` и `Procfile`:

1. Запушьте проект в GitHub.
2. Render → **New → Blueprint** → выберите репозиторий.
3. Заполните секреты: `DATABASE_URL` (Neon), `SUPERADMIN_PASSWORD`,
   `ADMIN_INITIAL_PASSWORD`, `POLZA_API_KEY`, `TELEGRAM_BOT_TOKEN`,
   `TELEGRAM_BOT_USERNAME`, `ALLOWED_ORIGINS`.
4. Start command уже прописан:
   `uvicorn app.main:app --app-dir backend --host 0.0.0.0 --port $PORT`.
5. Health check: `/api/health`.

> Бесплатный Render «засыпает» без трафика. Для настоящего 24/7 нужен платный
> инстанс, Railway с постоянным запуском или внешний пинг `/api/health`
> (cron-job.org / UptimeRobot) раз в 5 минут.

### Docker / VPS

```bash
cd d_voice_app
cp .env.example .env
docker compose up -d --build
```

Для HTTPS поставьте Caddy/Nginx/Traefik. В `.env`:

```env
APP_ENV=production
JWT_SECRET=<48+ случайных символов>
SUPERADMIN_PHONE=79241628305
SUPERADMIN_PASSWORD=<сильный пароль>
ADMIN_INITIAL_PASSWORD=<ваш VIP-пароль>
DATABASE_URL=postgresql://...
POLZA_API_KEY=<ключ Polza>
ALLOWED_HOSTS=voice.example.com
ALLOWED_ORIGINS=https://voice.example.com
TRUST_PROXY=true
PHONE_VERIFICATION_PROVIDER=telegram
```

`TRUST_PROXY=true` обязателен за реверс-прокси, иначе rate limit считает всех
клиентов одним IP.

## 2. Верификация номера через Telegram (0 ₽)

1. Создайте бота у `@BotFather`, получите токен и username.
2. В `.env`:

```env
PHONE_VERIFICATION_PROVIDER=telegram
TELEGRAM_GATEWAY=telegram
TELEGRAM_BOT_TOKEN=123456:AA...
TELEGRAM_BOT_USERNAME=voiceai_verify_bot
TELEGRAM_WEBHOOK_SECRET=<случайная строка>
```

3. Зарегистрируйте webhook:

```bash
curl "https://api.telegram.org/bot<TOKEN>/setWebhook" \
  -d "url=https://voice.example.com/api/telegram/webhook" \
  -d "secret_token=<TELEGRAM_WEBHOOK_SECRET>"
```

Пользователь на сайте нажимает «Получить код в Telegram», открывает бота,
нажимает **«📱 Поделиться контактом»**, бот проверяет номер и присылает
6-значный код. Код живёт 5 минут, максимум 3 попытки.

Без Telegram/SMS в `APP_ENV=development` включается локальный `dev`-режим:
код показывается на экране. В `production` при отсутствии провайдера регистрация
честно вернёт `503`.

Платные запасные провайдеры (заготовки): `SMS_RU_API_KEY`, `SMS_RU_SENDER`,
`FLASH_CALL_API_KEY`, `FLASH_CALL_API_URL`.

## 3. Windows `VoiceAI.exe` (pywebview + PyInstaller)

```cmd
cd d_voice_app\desktop_win
build_exe.cmd
```

Результат: `d_voice_app\downloads\VoiceAI.exe`.

- Без `VOICEAI_APP_URL` exe запускает встроенный FastAPI на `127.0.0.1:8765`
  (данные в `%APPDATA%\VoiceAI`).
- Для облачного режима задайте перед сборкой:
  ```cmd
  set VOICEAI_APP_URL=https://voiceai-api.onrender.com
  build_exe.cmd
  ```

Скрипт сам ставит `pywebview` и `pyinstaller` в venv. Первый билд занимает
несколько минут; антивирус может попросить подтверждение для нового exe.

## 4. Android `VoiceAI.apk` (Capacitor 7 + GitHub Actions)

Проект: `d_voice_app/mobile_android/`.

### Автосборка в GitHub

1. Запушьте репозиторий на GitHub.
2. Settings → Secrets → Actions → создайте **`VOICEAI_API_URL`** =
   `https://voiceai-api.onrender.com`.
3. Actions → **Build VoiceAI APK** → **Run workflow**.
4. Готовый `VoiceAI.apk` появится в Artifacts; при теге — в Releases.

Workflow: `.github/workflows/build_apk.yml`. Он ставит Node 20, JDK 21,
Android SDK, собирает web-ассеты с нужным API, добавляет Android-платформу,
разрешения `INTERNET` + `RECORD_AUDIO`, иконку AI.Voice и запускает
`./gradlew assembleDebug`.

### Локальная сборка

```powershell
cd d_voice_app\mobile_android
npm install
python scripts\prepare_web.py --api https://voiceai-api.onrender.com
npx cap add android
npx cap sync android
python scripts\patch_android.py
cd android
.\gradlew.bat assembleDebug
```

APK: `android\app\build\outputs\apk\debug\app-debug.apk`.
Скопируйте его в `d_voice_app\downloads\VoiceAI.apk` — кнопка на сайте начнёт
отдавать файл.

## 5. Кнопки скачивания

На сайте в подвале:

- `/download/windows` → `downloads/VoiceAI.exe` или `DOWNLOAD_WINDOWS_URL`;
- `/download/android` → `downloads/VoiceAI.apk` или `DOWNLOAD_ANDROID_URL`.

Если файла нет, страница покажет инструкцию по сборке.

## 6. PWA и SIP

PWA устанавливается из Chrome/Edge, service worker кэширует оболочку.
SIP-адаптер остаётся опциональным (`backend/sip_config.json`), для демо работает
браузерный голос.

## 7. Обновление и бэкапы

- PostgreSQL: бэкапы Neon (PITR) или `pg_dump`.
- SQLite: `backend/data/dvoice.sqlite3` (+ `-wal`, `-shm`).
- Секреты: `.env` не коммитится. Ротация `JWT_SECRET` разлогинивает всех.
- При смене домена обновите `ALLOWED_HOSTS`, `ALLOWED_ORIGINS`, `VOICEAI_API_URL`
  в GitHub Secrets и `client/config.js` для сборок.
