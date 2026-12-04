"""AI.Voice API — FastAPI application entrypoint.

Security posture (see docs/SECURITY_AUDIT.md):
* strict security headers + CSP, no inline scripts outside generated mockups
* rate limits on auth / calls / orders / support / mockups / tts
* role is always re-read from the database, never trusted from the JWT
* parameterized SQL everywhere, Pydantic v2 strict schemas, input sanitizing
"""
from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from slowapi.errors import RateLimitExceeded
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .catalog import BRAND_NAME, BRAND_TAGLINE, OPENING_PRESETS, PLAN_LIMITS, SERVICE_BY_ID
from .config import ROOT_DIR, settings
from .db import get_db, get_setting, init_db
from .ratelimit import limiter
from .routers import (
    admin,
    ai_models,
    auth,
    billing,
    mockups,
    reports,
    support,
    verification,
    vip,
    voice,
    voice_tts,
)
from .seed import ensure_superadmin
from .services import admin_password, call_sessions, model_router, sip, tts

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s :: %(message)s",
)
log = logging.getLogger("dvoice")

WEB_DIR = settings.client_dir
ASSETS_DIR = WEB_DIR / "assets"
DOWNLOADS_DIR = ROOT_DIR / "downloads"


async def _password_rotation_loop() -> None:
    """Every minute, rotate the SUPER_ADMIN password at local midnight."""
    while True:
        try:
            agen = get_db()
            db = await agen.__anext__()
            try:
                rotated = await admin_password.ensure_daily_rotation(db)
                if rotated:
                    log.info("Ежедневная смена пароля SUPER_ADMIN выполнена")
            finally:
                await agen.aclose()
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - the loop must survive provider outages
            log.warning("password rotation check failed: %s", type(exc).__name__)
        await asyncio.sleep(max(15, settings.password_rotate_check_sec))


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    from .db import get_db  # local import to keep module graph simple

    agen = get_db()
    db = await agen.__anext__()
    try:
        seeded = await ensure_superadmin(db)
        if seeded["created"]:
            log.info("SUPER_ADMIN id=%s, номер %s", seeded["id"], settings.superadmin_phone)
        stored_voice_key = await get_setting(db, "elevenlabs_api_key", "")
        if stored_voice_key:
            log.info("legacy cloud TTS keys are ignored: voices are local now")
        try:
            if settings.password_rotation_enabled:
                await admin_password.ensure_daily_rotation(db)
        except Exception as exc:  # noqa: BLE001 - startup must not fail on password file IO
            log.warning("initial password rotation failed: %s", type(exc).__name__)
    finally:
        await agen.aclose()
    rotation_task = (
        asyncio.create_task(_password_rotation_loop())
        if settings.password_rotation_enabled
        else None
    )
    log.info(
        "AI.Voice ready · AI=%s · model=%s · SIP=%s",
        bool(settings.polza_api_key),
        settings.polza_model,
        sip.status()["configured"],
    )
    try:
        yield
    finally:
        if rotation_task is not None:
            rotation_task.cancel()
            try:
                await rotation_task
            except asyncio.CancelledError:
                pass
        await model_router.router.aclose()
        log.info("AI.Voice stopped")


app = FastAPI(
    title="AI.Voice API",
    description="AI.Voice — интеллектуальная платформа многопоточных ИИ-продаж",
    version=settings.version,
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
    lifespan=lifespan,
)
app.state.limiter = limiter


def _rate_limited(request: Request, exc: RateLimitExceeded) -> JSONResponse:
    retry = 60
    try:
        retry = int(getattr(exc, "retry_after", 60) or 60)
    except (TypeError, ValueError):
        pass
    return JSONResponse(
        status_code=429,
        content={"detail": "Слишком много запросов. Попробуйте через минуту."},
        headers={"Retry-After": str(max(1, retry))},
    )


app.add_exception_handler(RateLimitExceeded, _rate_limited)


@app.middleware("http")
async def security_middleware(request: Request, call_next):
    length = request.headers.get("content-length")
    if length and length.isdigit() and int(length) > settings.max_body_bytes:
        return JSONResponse(status_code=413, content={"detail": "Слишком большой запрос"})

    response = await call_next(request)
    headers = response.headers
    headers["X-Content-Type-Options"] = "nosniff"
    headers["X-Frame-Options"] = "DENY"
    headers["Referrer-Policy"] = "no-referrer"
    headers["Cross-Origin-Opener-Policy"] = "same-origin"
    headers["Permissions-Policy"] = "microphone=(self), camera=(), geolocation=()"
    headers["X-Permitted-Cross-Domain-Policies"] = "none"
    ctype = headers.get("content-type", "")
    if ctype.startswith("text/html"):
        headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data:; font-src 'self'; connect-src 'self'; frame-src 'self'; "
            "media-src 'self' blob:; worker-src 'self'; manifest-src 'self'; "
            "object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'"
        )
    else:
        headers.setdefault("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'")
    if request.url.path.startswith("/api/") or request.url.path in {"/docs", "/openapi.json"}:
        headers["Cache-Control"] = "no-store"
        headers["X-Robots-Tag"] = "noindex, nofollow"
    if request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https":
        headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return response


if settings.allowed_hosts:
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=list(settings.allowed_hosts))

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST", "PATCH", "PUT", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-Device-Id"],
    max_age=600,
)


@app.get("/api/health")
async def health():
    return {
        "status": "ok",
        "version": settings.version,
        "env": settings.env,
        "brand": BRAND_NAME,
        "ai_configured": bool(settings.polza_api_key),
        "models": 1,
        "model": settings.polza_model,
        "active_calls": call_sessions.active(),
        "session_stats": call_sessions.stats(),
        "max_parallel_lines": 5,
        "tts": tts.catalog()["engine"] if tts.catalog()["available"] else "unavailable",
        "tts_elevenlabs_ready": tts.elevenlabs_ready(),
        "tts_elevenlabs_model": tts.ELEVENLABS_MODEL,
        "tts_elevenlabs_error": tts.elevenlabs_last_error() or None,
        "sip_configured": sip.status()["configured"],
    }


@app.get("/api/meta")
async def meta():
    return {
        "brand": {
            "name": BRAND_NAME,
            "tagline": BRAND_TAGLINE,
        },
        "sbp_phone": settings.sbp_phone,
        "trial": {"seconds": settings.trial_max_seconds, "turns": settings.trial_max_turns},
        "ai_configured": bool(settings.polza_api_key),
        "sip": sip.status(),
        "voice": tts.catalog(),
        "models": model_router.router.public_pool(),
        "openings": OPENING_PRESETS,
        "policy": {
            "trial": "1 тестовый звонок, строго 1 раз на номер",
            "roles": "SUPER_ADMIN назначается только сервером",
            "mockups": "только шаблонный демо-макет без рабочего функционала",
            "payments": "СБП + ручное подтверждение администратором",
            "models": "единая модель DeepSeek V4.1 Flash для диалогов, поддержки, резюме и VIP",
        },
        "tariffs": [
            {
                k: s[k]
                for k in ("id", "title", "price", "calls_per_day", "lines", "features", "subtitle")
                if k in s
            }
            for s in SERVICE_BY_ID.values()
            if s["kind"] == "tariff"
        ],
        "plan_limits": PLAN_LIMITS,
    }


@app.get("/api/security")
async def security_summary():
    return {
        "headers": "CSP, HSTS(https), nosniff, frame-deny, no-referrer",
        "auth": "JWT HS256 + token_version revocation; role from DB",
        "limits": "per-IP rate limits on auth, calls, orders, support, mockups, tts",
        "secrets": "server-side .env only; redaction filter on AI output",
        "injection": "parameterized SQL; Pydantic strict schemas; output via textContent",
        "isolation": "one async session + lock per call; transcripts never shared",
    }


app.include_router(auth.router)
app.include_router(verification.router)
app.include_router(voice.router)
app.include_router(voice_tts.router)
app.include_router(voice_tts.compat_router)
app.include_router(ai_models.router)
app.include_router(billing.router)
app.include_router(support.router)
app.include_router(mockups.router)
app.include_router(reports.router)
app.include_router(vip.router)
app.include_router(admin.router)


@app.get("/", include_in_schema=False)
async def index():
    return FileResponse(WEB_DIR / "index.html", headers={"Cache-Control": "no-cache"})


@app.get("/sw.js", include_in_schema=False)
async def service_worker():
    return FileResponse(
        WEB_DIR / "sw.js",
        media_type="application/javascript",
        headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": "/"},
    )


@app.get("/manifest.webmanifest", include_in_schema=False)
async def manifest():
    return FileResponse(WEB_DIR / "manifest.webmanifest", media_type="application/manifest+json")


@app.get("/manifest.json", include_in_schema=False)
async def manifest_json():
    # Alias kept for packaging tools that expect the classic file name.
    return FileResponse(WEB_DIR / "manifest.json", media_type="application/manifest+json")


@app.get("/config.js", include_in_schema=False)
async def client_config():
    return FileResponse(
        WEB_DIR / "config.js",
        media_type="application/javascript",
        headers={"Cache-Control": "no-cache"},
    )


@app.get("/favicon.ico", include_in_schema=False)
async def favicon():
    return FileResponse(WEB_DIR / "assets" / "icons" / "favicon-32.png", media_type="image/png")


@app.get("/robots.txt", include_in_schema=False)
async def robots():
    return PlainTextResponse("User-agent: *\nDisallow: /api/\n")


def _download(filename: str, configured_url: str, label: str):
    if configured_url:
        return RedirectResponse(configured_url, status_code=307)
    path = DOWNLOADS_DIR / filename
    if path.is_file():
        return FileResponse(path, filename=filename, media_type="application/octet-stream")
    return HTMLResponse(
        "<!doctype html><meta charset='utf-8'><title>AI.Voice — сборка</title>"
        "<body style='font-family:system-ui;background:#080a0f;color:#e8ebf5;padding:40px;line-height:1.6'>"
        f"<h1>{label}</h1><p>Файл ещё не собран на этом сервере.</p>"
        "<p>Инструкция: <code>d_voice_app/docs/DEPLOY_WINDOWS_ANDROID.md</code> "
        "(Windows: <code>desktop_win/build_exe.cmd</code>; Android: GitHub Actions "
        "<code>.github/workflows/build_apk.yml</code>).</p>"
        "<p>Либо задайте <code>DOWNLOAD_WINDOWS_URL</code> / <code>DOWNLOAD_ANDROID_URL</code> в .env.</p>"
        "<p><a style='color:#8ea2ff' href='/'>← Вернуться в AI.Voice</a></p></body>",
        status_code=404,
    )


@app.get("/download/windows", include_in_schema=False)
async def download_windows():
    return _download("VoiceAI.exe", settings.download_windows_url, "AI.Voice для Windows")


@app.get("/download/android", include_in_schema=False)
async def download_android():
    return _download("VoiceAI.apk", settings.download_android_url, "AI.Voice для Android")


if ASSETS_DIR.exists():
    app.mount("/assets", StaticFiles(directory=ASSETS_DIR), name="assets")
else:  # pragma: no cover - packaging safety net
    log.warning("Client assets not found at %s", ASSETS_DIR)

# Voice previews are generated fresh by /api/voice/preview/{voice_key} and are
# never stored on disk, so the old /audio_previews static mount is gone: a
# stale MP3 recorded by Adam/Charlotte or the edge-tts fallback can no longer
# be served by any URL.
