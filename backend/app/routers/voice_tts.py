"""Neural voice: Polza AI TTS + edge-tts fallback, MP3 only (no browser TTS)."""
from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException, Query, Request, Response, status

from ..config import settings
from ..ratelimit import limiter
from ..schemas import TtsRequest
from ..services import tts

log = logging.getLogger("voiceai.voice-tts")
router = APIRouter(prefix="/api/voice", tags=["voice"])
compat_router = APIRouter(prefix="/api", tags=["tts"])

PREVIEW_TEXT = (
    "Здравствуйте! Это AI.Voice — платформа голосовых продаж. "
    "Смотрите, я звоню вашим клиентам, отвечаю на вопросы — и закрываю сделки круглосуточно."
)


def _catalog_payload() -> dict:
    catalog = tts.catalog()
    return {
        "voices": catalog["voices"],
        "library": catalog.get("library", []),
        "default": catalog["default"],
        "defaults": catalog.get("defaults", {}),
        "speed": catalog.get("speed", 1.12),
        "speed_en": catalog.get("speed_en", 1.08),
        "speed_range": catalog.get("speed_range", [1.0, 1.45]),
        "fillers": catalog["fillers"],
        "engine": catalog["engine"],
        "primary": catalog["primary"],
        "fallback": catalog["fallback"],
        "elevenlabs_ready": catalog.get("elevenlabs_ready", False),
        "elevenlabs_model": catalog.get("elevenlabs_model", ""),
        "elevenlabs_voices": catalog.get("elevenlabs_voices", {}),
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


PROVIDER_LABEL = "elevenlabs"


def _provider_headers(meta: dict[str, str]) -> dict[str, str]:
    """X-TTS-Provider: elevenlabs when the studio voice really spoke, else fallback.

    The raw engine stays available in X-TTS-Engine so a 200 response can never
    hide which engine actually produced the bytes. When the key is configured
    but ElevenLabs still failed, X-TTS-Error carries the reason.
    """
    engine = str(meta.get("provider") or "fallback")
    provider = PROVIDER_LABEL if engine == "elevenlabs" else "fallback"
    headers = {
        "X-TTS-Provider": provider,
        "X-TTS-Engine": engine,
        "X-TTS-Model": str(meta.get("model", "")),
        "X-TTS-Cached": str(meta.get("cached", "0")),
    }
    if provider == "fallback" and tts.elevenlabs_ready():
        headers["X-TTS-Error"] = (tts.elevenlabs_last_error() or "unknown")[:200]
    return headers


async def _synthesize(text: str, voice: str | None, rate, pitch, lang: str = "ru", speed: float = 1.12) -> Response:
    try:
        audio, meta = await tts.synthesize_speech(
            text, voice=voice, rate=rate, pitch=pitch, lang=lang, speed=speed
        )
    except tts.TtsInputError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc
    except tts.TtsUnavailable as exc:
        log.warning("tts unavailable: %s", exc)
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Нейроголос временно недоступен. Попробуйте через минуту.",
        ) from exc
    headers = {
        "Cache-Control": "no-store",
        "X-Voice": meta["voice"],
        "X-Voice-Rate": meta["rate"],
        "X-Voice-Pitch": meta["pitch"],
        **_provider_headers(meta),
        "Content-Length": str(len(audio)),
    }
    return Response(content=audio, media_type=meta.get("mime", "audio/mpeg"), headers=headers)


@router.post("/tts")
@limiter.limit("120/minute;1200/hour")
async def synthesize(request: Request, payload: TtsRequest):
    return await _synthesize(payload.text, payload.voice, payload.rate, payload.pitch, payload.lang, payload.speed)


@router.get("/preview/{voice_key}")
@limiter.limit("12/minute")
async def preview_voice(
    request: Request,
    voice_key: str,
    speed: float = Query(default=1.12, ge=1.0, le=1.45),
    lang: str = Query(default="ru", pattern=r"^(ru|en)$"),
    text: str | None = Query(default=None, max_length=tts.MAX_TEXT),
):
    """Fresh preview for a voice card; optional custom text from the call opener."""
    try:
        audio, meta = await tts.preview_voice(voice_key, speed, lang, text=text)
    except tts.TtsInputError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc
    except tts.TtsUnavailable as exc:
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
async def synthesize_compat(request: Request, payload: TtsRequest):
    """Stable public alias requested by the product API: POST /api/tts."""
    return await _synthesize(payload.text, payload.voice, payload.rate, payload.pitch, payload.lang)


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
