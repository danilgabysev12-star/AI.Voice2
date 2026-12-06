"""Neural voice: Polza AI TTS + edge-tts fallback, MP3 only (no browser TTS)."""
from __future__ import annotations

import logging
import re

import aiosqlite
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status

from ..config import settings
from ..db import get_db
from ..deps import get_optional_user
from ..ratelimit import limiter
from ..schemas import TtsRequest
from ..security import client_ip
from ..services import antifraud, tts, translate

log = logging.getLogger("voiceai.voice-tts")
router = APIRouter(prefix="/api/voice", tags=["voice"])
compat_router = APIRouter(prefix="/api", tags=["tts"])

PREVIEW_TEXT = (
    "Здравствуйте! Это AI.Voice — платформа голосовых продаж. "
    "Смотрите, я звоню вашим клиентам, отвечаю на вопросы — и закрываю сделки круглосуточно."
)
PREVIEW_TEXT_EN = (
    "Hello! This is AI Voice, the platform for automated sales calls. "
    "I call your customers, answer their questions and book appointments around the clock."
)


def _is_english(lang: str | None) -> bool:
    return str(lang or "ru").lower().startswith("en")


def _catalog_payload() -> dict:
    catalog = tts.catalog()
    return {
        "voices": catalog["voices"],
        "library": catalog.get("library", []),
        "default": catalog["default"],
        "defaults": catalog.get("defaults", {}),
        "speed": catalog.get("speed", 1.0),
        "speed_en": catalog.get("speed_en", 1.0),
        "speed_range": catalog.get("speed_range", [1.0, 1.45]),
        "fillers": catalog["fillers"],
        "engine": catalog["engine"],
        "primary": catalog["primary"],
        "fallback": catalog["fallback"],
        "polza_tts_ready": catalog.get("polza_tts_ready", False),
        "polza_tts_model": catalog.get("polza_tts_model", ""),
        "polza_tts_voices": catalog.get("polza_tts_voices", {}),
        "elevenlabs_ready": catalog.get("elevenlabs_ready", False),
        "elevenlabs_model": catalog.get("elevenlabs_model", ""),
        "elevenlabs_settings": catalog.get("elevenlabs_settings", {}),
        "elevenlabs_settings_ru": catalog.get("elevenlabs_settings_ru", {}),
        "elevenlabs_voices": catalog.get("elevenlabs_voices", {}),
        "elevenlabs_voices_ru": catalog.get("elevenlabs_voices_ru", {}),
        "kokoro_ready": catalog.get("kokoro_ready", False),
        "kokoro_note": catalog.get("kokoro_note", ""),
        "instructions": catalog["instructions"],
        "available": catalog["available"],
        "preview_text": PREVIEW_TEXT,
        "max_text": tts.MAX_TEXT,
    }


@router.get("/voices")
async def voices():
    return _catalog_payload()


def _header_text(value: object, limit: int = 220) -> str:
    """Header-safe text: no CR/LF, no control chars, no non-latin1 (no Cyrillic)."""
    text = str(value or "").replace("\r", " ").replace("\n", " ").replace("\t", " ")
    cleaned = "".join(ch if 32 <= ord(ch) < 127 else "?" for ch in text)
    return re.sub(r"\s{2,}", " ", cleaned).strip()[:limit]


def _provider_label(meta: dict[str, str]) -> str:
    """Exact engine + voice that really produced these bytes.

    Shown verbatim in the UI under the «Прослушать голос» button, so it must
    name both the engine and the voice: `Polza gpt-4o-mini-tts (verse)`.
    """
    engine = str(meta.get("provider") or "fallback")
    model = str(meta.get("model") or "")
    if engine == "polza":
        short_model = model.split("/")[-1] or "gpt-4o-mini-tts"
        return f"Polza {short_model} ({meta.get('polza_voice') or '?'})"
    if engine == "edge-tts":
        voice = model or str(meta.get("voice") or "edge neural voice")
        if tts.polza_tts_ready():
            reason = tts.polza_tts_last_error() or "Polza.ai request failed"
            return f"edge-tts ({voice}) fallback: {reason}"
        return f"edge-tts ({voice}) fallback: POLZA_API_KEY is not set"
    if engine == "elevenlabs":
        return f"ElevenLabs {model} ({meta.get('voice_key') or ''})".strip()
    if engine == "kokoro":
        return f"Kokoro-ONNX ({meta.get('voice') or 'local CPU'})"
    return f"server fallback ({engine})"


def _provider_headers(meta: dict[str, str]) -> dict[str, str]:
    """X-TTS-Provider names the real engine and voice; X-TTS-Engine the id.

    The raw engine stays available in X-TTS-Engine (stable, machine-readable),
    while X-TTS-Provider is the human label rendered in the interface. When
    Polza.ai is configured but the voice came from the reserve, the header
    carries the fallback reason instead of hiding it.
    """
    engine = str(meta.get("provider") or "fallback")
    provider = engine if engine in {"polza", "elevenlabs", "edge-tts", "kokoro"} else "fallback"
    headers = {
        "X-TTS-Provider": _header_text(_provider_label(meta)),
        "X-TTS-Engine": _header_text(provider),
        "X-TTS-Model": _header_text(meta.get("model", "")),
        "X-TTS-Voice": _header_text(meta.get("polza_voice") or meta.get("voice") or ""),
        "X-TTS-Cached": str(meta.get("cached", "0")),
    }
    if provider != "polza" and tts.polza_tts_ready():
        headers["X-TTS-Error"] = _header_text(
            tts.polza_tts_last_error() or "Polza.ai request failed"
        )
    elif provider == "fallback" and tts.elevenlabs_ready():
        headers["X-TTS-Error"] = _header_text(tts.elevenlabs_last_error() or "unknown")
    return headers


async def _synthesize(
    text: str,
    voice: str | None,
    rate=None,
    pitch=None,
    lang: str = "ru",
    speed: float = 1.0,
) -> Response:
    """One audio response for every route: central `synthesize_speech`.

    `voice` may be a catalog key (`eugene`, `xenia`, ...) or `male` / `female`.
    Polza.ai `openai/gpt-4o-mini-tts` answers first; edge-tts is only used
    after a real failure, which is already logged by the service.
    """
    try:
        audio, meta = await tts.synthesize_speech(
            text, voice, lang, speed, rate=rate, pitch=pitch
        )
    except tts.TtsInputError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc
    except tts.TtsUnavailable as exc:
        log.warning("tts unavailable: %s", exc)
        if tts.polza_tts_ready():
            detail = (
                "Polza.ai не отдал живой голос openai/gpt-4o-mini-tts, "
                "резервный edge-tts тоже недоступен. "
                f"Причина: {exc}"
            )
        else:
            detail = "Нейроголос временно недоступен. Попробуйте через минуту."
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, detail) from exc
    headers = {
        "Cache-Control": "no-store",
        "X-Voice": meta["voice"],
        "X-Voice-Rate": meta["rate"],
        "X-Voice-Pitch": meta["pitch"],
        **_provider_headers(meta),
        "Content-Length": str(len(audio)),
    }
    return Response(content=audio, media_type=meta.get("mime", "audio/mpeg"), headers=headers)


async def _guard_voice(request: Request, db, user: dict | None, text: str) -> None:
    """Block (and ban an authenticated account for) fraudulent spoken text."""
    await antifraud.guard(
        db, user, (text,), ip=client_ip(request), action="voice.speak"
    )


async def _speakable(text: str, lang: str | None) -> str:
    """EN edition never voices Russian: translate stray Cyrillic first."""
    if _is_english(lang) and translate.has_cyrillic(text):
        return await translate.to_english(text)
    return text


@router.post("/tts")
@limiter.limit("120/minute;1200/hour")
async def synthesize(
    request: Request,
    payload: TtsRequest,
    user: dict | None = Depends(get_optional_user),
    db: aiosqlite.Connection = Depends(get_db),
):
    await _guard_voice(request, db, user, payload.text)
    text = await _speakable(payload.text, payload.lang)
    return await _synthesize(text, payload.voice, payload.rate, payload.pitch, payload.lang, payload.speed)


@router.get("/preview/{voice_key}")
@limiter.limit("12/minute")
async def preview_voice(
    request: Request,
    voice_key: str,
    speed: float = Query(default=1.0, ge=1.0, le=1.45),
    lang: str = Query(default="ru", pattern=r"^(ru|en)$"),
    text: str | None = Query(default=None, max_length=tts.MAX_TEXT),
    user: dict | None = Depends(get_optional_user),
    db: aiosqlite.Connection = Depends(get_db),
):
    """Fresh preview for a voice card; optional custom text from the call opener."""
    phrase = (text or "").strip()
    if phrase:
        await _guard_voice(request, db, user, phrase)
    elif _is_english(lang):
        phrase = PREVIEW_TEXT_EN
    else:
        phrase = PREVIEW_TEXT
    phrase = await _speakable(phrase, lang)
    try:
        audio, meta = await tts.preview_voice(voice_key, speed, lang, text=phrase)
    except tts.TtsInputError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc
    except tts.TtsUnavailable as exc:
        if tts.polza_tts_ready():
            raise HTTPException(
                status.HTTP_503_SERVICE_UNAVAILABLE,
                "Polza.ai не отдал живой голос openai/gpt-4o-mini-tts, "
                f"резервный edge-tts тоже недоступен. Причина: {exc}",
            ) from exc
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Превью временно недоступно. Попробуйте через минуту.",
        ) from exc
    return Response(
        content=audio,
        media_type="audio/mpeg",
        headers={
            # Never let a CDN/browser pin a stale (edge-tts) preview.
            "Cache-Control": "no-store, max-age=0",
            **_provider_headers(meta),
            "X-Voice": meta["voice"],
            "Content-Length": str(len(audio)),
        },
    )


@compat_router.post("/tts")
@limiter.limit("120/minute;1200/hour")
async def synthesize_compat(
    request: Request,
    payload: TtsRequest,
    user: dict | None = Depends(get_optional_user),
    db: aiosqlite.Connection = Depends(get_db),
):
    """Stable public alias requested by the product API: POST /api/tts."""
    await _guard_voice(request, db, user, payload.text)
    text = await _speakable(payload.text, payload.lang)
    return await _synthesize(text, payload.voice, payload.rate, payload.pitch, payload.lang)


@router.get("/preview")
@limiter.limit("20/minute")
async def preview(request: Request):
    return await _synthesize(
        PREVIEW_TEXT, settings.tts_voice, settings.tts_rate, settings.tts_pitch
    )


@compat_router.get("/tts/preview")
@limiter.limit("20/minute")
async def preview_compat(request: Request):
    return await _synthesize(
        PREVIEW_TEXT, settings.tts_voice, settings.tts_rate, settings.tts_pitch
    )
