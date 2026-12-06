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
import re
import secrets
from contextlib import asynccontextmanager

import httpx
from fastapi import Depends, FastAPI, HTTPException, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from slowapi.errors import RateLimitExceeded
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .catalog import BRAND_NAME, BRAND_TAGLINE, OPENING_PRESETS, PLAN_LIMITS, SERVICE_BY_ID
from .config import AUTH_ENABLED, ROOT_DIR, settings
from .db import audit, execute, fetchall, fetchone, get_db, get_setting, init_db, utcnow
from .deps import get_current_user
from .ratelimit import limiter
from .routers import (
    admin,
    ai_models,
    auth,
    billing,
    mockups,
    phone,
    reports,
    support,
    user_state,
    verification,
    vip,
    voice,
    voice_tts,
)
from .seed import configured_password, ensure_superadmin
from .security import client_ip
from .services import (
    admin_password,
    call_sessions,
    demo_hosting,
    model_router,
    phone_bridge,
    sip,
    tts,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s :: %(message)s",
)
log = logging.getLogger("dvoice")

WEB_DIR = settings.client_dir
ASSETS_DIR = WEB_DIR / "assets"
DOWNLOADS_DIR = ROOT_DIR / "downloads"
STATIC_DIR = ROOT_DIR / "backend" / "static"
VOICE_PRESETS_DIR = STATIC_DIR / "voice_presets"
PHONE_HTML = WEB_DIR.parent / "phone.html"
if not PHONE_HTML.is_file():  # packaging fallback: client/web/phone.html
    PHONE_HTML = WEB_DIR / "phone.html"

# Public demo pages are generated HTML, so they are served in an opaque origin
# without scripts: a shared mockup can never read the cabinet session or call out.
DEMO_CSP = (
    "sandbox; default-src 'none'; img-src data: https:; "
    "style-src 'unsafe-inline' https:; font-src data: https:; "
    "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)
DEMO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{8,40}$")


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
        # A fixed password must never be overwritten by the daily random
        # rotation; otherwise the documented VIP login stops working.
        rotation_enabled = settings.password_rotation_enabled and not configured_password()
        try:
            if rotation_enabled:
                await admin_password.ensure_daily_rotation(db)
        except Exception as exc:  # noqa: BLE001 - startup must not fail on password file IO
            log.warning("initial password rotation failed: %s", type(exc).__name__)
    finally:
        await agen.aclose()
    rotation_task = (
        asyncio.create_task(_password_rotation_loop())
        if rotation_enabled
        else None
    )
    log.info(
        "AI.Voice ready · AI=%s · model=%s · SIP=%s · auth=%s",
        bool(settings.polza_api_key),
        settings.polza_model,
        sip.status()["configured"],
        # The free tier runs with AUTH_ENABLED=false: the cabinet opens as the
        # built-in guest administrator. A dedicated server flips one variable
        # back to true and the mandatory login returns.
        "enabled" if AUTH_ENABLED else "disabled (guest cabinet)",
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
    if ctype.startswith("text/html") and request.url.path.startswith("/demo/"):
        headers["Content-Security-Policy"] = DEMO_CSP
    elif ctype.startswith("text/html"):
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
    # Voice diagnostics must be readable by the web client on another origin:
    # without this list the browser hides X-TTS-Provider and the UI could never
    # show which engine and voice actually answered.
    expose_headers=[
        "X-TTS-Provider",
        "X-TTS-Engine",
        "X-TTS-Model",
        "X-TTS-Voice",
        "X-TTS-Cached",
        "X-TTS-Error",
        "X-Voice",
        "X-Voice-Rate",
        "X-Voice-Pitch",
    ],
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
        # false = guest/demo cabinet without a login (AUTH_ENABLED=false).
        "auth_enabled": AUTH_ENABLED,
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
        "phone_bridge": phone_bridge.stats(),
        # Persistence diagnostics: db_persistent=false means the container
        # filesystem is ephemeral and accounts/settings will not survive a
        # restart — set DATABASE_URL (Neon/Postgres) or a mounted DATA_DIR.
        "db_backend": settings.db_backend,
        "db_persistent": settings.db_persistent,
    }


@app.get("/api/meta")
async def meta():
    return {
        "brand": {
            "name": BRAND_NAME,
            "tagline": BRAND_TAGLINE,
        },
        "sbp_phone": settings.sbp_phone,
        # The client reads this to decide whether to open the cabinet or the
        # login form; AUTH_ENABLED=false means "no login, guest admin".
        "auth_enabled": AUTH_ENABLED,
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
app.include_router(user_state.router)
app.include_router(verification.router)
app.include_router(voice.router)
app.include_router(voice_tts.router)
app.include_router(voice_tts.compat_router)
app.include_router(phone.router)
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


@app.get("/phone", include_in_schema=False)
async def phone_screen():
    """Instant incoming-call screen for the second smartphone (QR target)."""
    if not PHONE_HTML.is_file():  # pragma: no cover - packaging safety net
        return HTMLResponse(
            "<!doctype html><meta charset='utf-8'><title>AI.Voice</title>"
            "<body style='font-family:system-ui;background:#080a0f;color:#e8ebf5;padding:32px'>"
            "<h1>Экран телефона не найден</h1>"
            "<p>Файл <code>client/phone.html</code> отсутствует в сборке.</p>"
            "<p><a style='color:#8ea2ff' href='/'>← Вернуться в AI.Voice</a></p></body>",
            status_code=404,
        )
    return FileResponse(PHONE_HTML, headers={"Cache-Control": "no-cache"})


@app.get("/demo/{demo_id}", include_in_schema=False)
async def public_demo(demo_id: str, db=Depends(get_db)):
    """Shareable demo website for one client (WhatsApp / Telegram link).

    Both generated mockups and VIP sites live in SQLite/Postgres; the page is
    read-only and served under the sandbox CSP above, so a shared link opens the
    real layout without ever exposing the operator's cabinet.
    """
    if not DEMO_ID_RE.match(demo_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Демо не найдено")
    # Persistent demo storage comes first: /demo/<slug> must resolve after a
    # restart, a deploy or a Render cold start, not only inside one process.
    row = await fetchone(db, "SELECT html FROM demo_sites WHERE slug = ?", (demo_id,))
    if row is None:
        row = await fetchone(db, "SELECT html FROM mockups WHERE id = ?", (demo_id,))
    if row is None:
        row = await fetchone(db, "SELECT html FROM vip_projects WHERE id = ?", (demo_id,))
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Демо не найдено")
    return HTMLResponse(
        row["html"],
        headers={
            "Cache-Control": "public, max-age=300",
            "X-Robots-Tag": "noindex, nofollow",
            "Content-Security-Policy": DEMO_CSP,
        },
    )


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


@app.post("/api/demos")
async def create_demo(
    request: Request,
    user: dict = Depends(get_current_user),
    db=Depends(get_db),
):
    """Persist a generated demo site and return its permanent public URL.

    ``provider`` is ``render`` (default), ``github_pages`` or ``netlify``.
    Every demo is written to the ``demo_sites`` table (PostgreSQL/Neon when
    ``DATABASE_URL`` is set, SQLite otherwise) and never kept in process memory,
    so a shared ``/demo/<slug>`` link keeps working after restarts and deploys.
    """
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Невалидный JSON")

    html = body.get("html", "")
    title = str(body.get("title", "Демо-сайт AI.Voice"))[:200]
    slug = str(body.get("slug", "") or secrets.token_urlsafe(8))[:40]
    provider = str(body.get("provider", "render")).strip().lower()
    if provider not in ("render", "github_pages", "netlify"):
        provider = "render"

    if not html or not isinstance(html, str) or len(html) < 50:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "HTML слишком короткий или пустой")

    # The canonical link always resolves through our own HTTPS API, so
    # «Открыть демо-сайт» and the WhatsApp/Telegram buttons never get a 404.
    local_url = f"{str(request.base_url).rstrip('/')}/demo/{slug}"
    hosting = await demo_hosting.publish(provider, slug, html)
    public_url = hosting.get("public_url") or local_url

    await execute(
        db,
        "INSERT INTO demo_sites(id, slug, provider, public_url, title, html, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(slug) DO UPDATE SET provider = excluded.provider, "
        "public_url = excluded.public_url, title = excluded.title, html = excluded.html",
        (secrets.token_urlsafe(12), slug, provider, public_url, title, html, utcnow()),
    )
    await audit(db, user["id"], "demo.create", f"demo={slug} provider={provider}", client_ip(request))
    return {
        "id": slug,
        "slug": slug,
        "provider": provider,
        "url": f"/demo/{slug}",
        "full_url": public_url,
        "public_url": public_url,
        "local_url": local_url,
        "note": hosting.get("note", ""),
    }


@app.get("/api/demos")
async def list_demos(
    user: dict = Depends(get_current_user),
    db=Depends(get_db),
):
    """The most recent demo sites, newest first."""
    rows = await fetchall(
        db,
        "SELECT slug, provider, public_url, title, created_at FROM demo_sites "
        "ORDER BY created_at DESC LIMIT 50",
    )
    return {"demos": [dict(row) for row in rows]}


RELEASE_TAG = settings.release_tag
RELEASE_REPO = settings.release_repo


def _release_candidates(filename: str, configured_url: str) -> list[str]:
    """Upstream URLs for a release asset, tried in order (all proxied)."""
    urls: list[str] = []
    if configured_url.strip().lower().startswith(("http://", "https://")):
        urls.append(configured_url.strip())
    if RELEASE_REPO:
        urls.append(
            f"https://github.com/{RELEASE_REPO}/releases/download/{RELEASE_TAG}/{filename}"
        )
        urls.append(
            f"https://github.com/{RELEASE_REPO}/releases/latest/download/{filename}"
        )
    return list(dict.fromkeys(urls))


async def _stream_asset(
    filename: str,
    download_name: str,
    configured_url: str = "",
    *,
    inline: bool = False,
    media_type: str = "application/octet-stream",
):
    """Proxy a release asset through our own HTTPS domain.

    The browser only ever talks to https://aivoice-api.onrender.com: no redirect
    to github.com, the bytes are streamed through this endpoint and the response
    carries ``Content-Disposition: attachment; filename="AI.Voice.exe"``.
    """
    upstream_error = ""
    for url in _release_candidates(filename, configured_url):
        client = httpx.AsyncClient(
            follow_redirects=True,
            timeout=httpx.Timeout(20.0, connect=10.0, read=600.0),
        )
        try:
            request = client.build_request(
                "GET",
                url,
                headers={
                    "User-Agent": "AI.Voice-download-proxy/1.0",
                    # Identity encoding keeps upstream Content-Length valid while
                    # the bytes are re-streamed to the client.
                    "Accept-Encoding": "identity",
                    "Accept": "application/octet-stream, text/plain;q=0.9, */*;q=0.8",
                },
            )
            upstream = await client.send(request, stream=True)
        except (httpx.HTTPError, OSError, ValueError) as exc:
            upstream_error = f"{type(exc).__name__} for {url}"
            try:
                await client.aclose()
            except Exception:  # noqa: BLE001 - cleanup must never mask the failure
                pass
            continue
        if upstream.status_code != status.HTTP_200_OK:
            upstream_error = f"upstream {upstream.status_code} for {url}"
            await upstream.aclose()
            await client.aclose()
            continue

        async def body(upstream=upstream, client=client):
            try:
                async for chunk in upstream.aiter_bytes(64 * 1024):
                    yield chunk
            finally:
                await upstream.aclose()
                await client.aclose()

        disposition = "inline" if inline else "attachment"
        headers = {
            "Content-Disposition": f'{disposition}; filename="{download_name}"',
            "Cache-Control": "no-store, max-age=0",
            "X-Content-Type-Options": "nosniff",
            "X-AI-Voice-Download": download_name,
            "X-AI-Voice-Served-By": "https://aivoice-api.onrender.com",
        }
        length = upstream.headers.get("content-length")
        if length and length.isdigit():
            headers["Content-Length"] = length
        log.info("download %s proxied from %s", download_name, url)
        return StreamingResponse(body(), media_type=media_type, headers=headers)

    # Builds may also live on the server itself (local/dev fallback).
    local = DOWNLOADS_DIR / filename
    if local.is_file():
        return FileResponse(
            local,
            filename=download_name,
            media_type=media_type,
            headers={"Cache-Control": "no-cache"},
        )
    log.warning("download %s unavailable: %s", download_name, upstream_error)
    return HTMLResponse(
        "<!doctype html><meta charset='utf-8'><title>AI.Voice — сборка</title>"
        "<body style='font-family:system-ui;background:#080a0f;color:#e8ebf5;padding:40px;line-height:1.6'>"
        f"<h1>{download_name}</h1><p>Файл ещё не собран или релиз недоступен.</p>"
        "<p>GitHub Actions: <code>.github/workflows/build-apps.yml</code> — job «Publish "
        "latest release with SHA-256» кладёт <code>AI.Voice.exe</code>, "
        "<code>AI.Voice.apk</code> и <code>SHA256SUMS.txt</code> в релиз "
        f"<code>{RELEASE_TAG}</code>.</p>"
        "<p><a style='color:#8ea2ff' href='/'>← Вернуться в AI.Voice</a></p></body>",
        status_code=404,
    )


@app.get("/download/windows", include_in_schema=False)
async def download_windows():
    return await _stream_asset(
        "AI.Voice.exe", "AI.Voice.exe", settings.download_windows_url
    )


@app.get("/download/android", include_in_schema=False)
async def download_android():
    return await _stream_asset(
        "AI.Voice.apk", "AI.Voice.apk", settings.download_android_url
    )


@app.get("/download/sha256", include_in_schema=False)
async def download_sha256():
    """SHA-256 checksums of both builds, served from our own domain."""
    return await _stream_asset(
        "SHA256SUMS.txt",
        "SHA256SUMS.txt",
        "",
        inline=True,
        media_type="text/plain; charset=utf-8",
    )


if ASSETS_DIR.exists():
    app.mount("/assets", StaticFiles(directory=ASSETS_DIR), name="assets")
else:  # pragma: no cover - packaging safety net
    log.warning("Client assets not found at %s", ASSETS_DIR)

# Mount voice presets as static files so /api/voice/presets/{filename} serves them.
if VOICE_PRESETS_DIR.exists():
    app.mount("/api/voice/presets", StaticFiles(directory=VOICE_PRESETS_DIR), name="voice_presets")
else:
    log.info("No voice_presets directory at %s", VOICE_PRESETS_DIR)

# Voice previews are generated fresh by /api/voice/preview/{voice_key} and are
# never stored on disk, so the old /audio_previews static mount is gone: a
# stale MP3 recorded by Adam/Charlotte or the edge-tts fallback can no longer
# be served by any URL.
