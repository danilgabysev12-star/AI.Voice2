"""Neural voice: Polza AI TTS + edge-tts fallback, MP3 only (no browser TTS).
Voice presets from static/voice_presets/ serve as default samples."""
from __future__ import annotations

import asyncio
import json
import logging
import re
from pathlib import Path

import aiosqlite
from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
    status,
)
from fastapi.responses import FileResponse

from ..config import settings
from ..db import execute, fetchall, fetchone, get_db, get_setting, utcnow
from ..deps import get_current_user, get_optional_user
from ..ratelimit import limiter
from ..schemas import HumanizeRequest, SpeakerStyleRequest, TtsRequest
from ..security import client_ip
from ..services import antifraud, speaker, tts, translate
from ..services import model_router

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

# The four speaker slots, keyed by (lang, gender). Each stores its own reference
# sample + measured profile + optional ElevenLabs Instant Voice Clone.
SLOT_DEFS: tuple[tuple[str, str, str], ...] = (
    ("ru", "male", "🇷🇺 Русский — Мужской диктор"),
    ("ru", "female", "🇷🇺 Русский — Женский диктор"),
    ("en", "male", "🇺🇸 Английский — Мужской диктор"),
    ("en", "female", "🇺🇸 Английский — Женский диктор"),
)
SLOT_LABEL = {(lang, gender): label for lang, gender, label in SLOT_DEFS}

# Path to built-in voice presets (real human speaker samples from open datasets).
_VOICE_PRESETS_DIR = Path(__file__).resolve().parents[2] / "static" / "voice_presets"
_PRESET_NAMES = {
    "ru_male": "🇷🇺 Русский диктор (мужской)",
    "ru_female": "🇷🇺 Русский диктор (женский)",
    "en_male": "🇺🇸 English speaker (male)",
    "en_female": "🇺🇸 English speaker (female)",
}


def _preset_path(lang: str, gender: str) -> Path | None:
    """Return the path to the built-in voice preset file, or None."""
    filename = f"{lang}_{gender}.wav"
    candidate = _VOICE_PRESETS_DIR / filename
    return candidate if candidate.is_file() else None


def _has_preset(lang: str, gender: str) -> bool:
    return _preset_path(lang, gender) is not None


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
        "polza_tts_voices_en": catalog.get("polza_tts_voices_en", {}),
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
    *,
    style: str | None = None,
    profile: dict | None = None,
    auto_breath: bool = False,
) -> Response:
    """One audio response for every route: central `synthesize_speech`.

    `voice` may be a catalog key (`eugene`, `xenia`, ...) or `male` / `female`.
    Polza.ai `openai/gpt-4o-mini-tts` answers first; edge-tts is only used
    after a real failure, which is already logged by the service.
    """
    try:
        audio, meta = await tts.synthesize_speech(
            text,
            voice,
            lang,
            speed,
            rate=rate,
            pitch=pitch,
            style=style,
            profile=profile,
            auto_breath=auto_breath,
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


async def _load_profile_row(db, user: dict | None, lang: str = "ru", gender: str = "male") -> dict | None:
    """The persisted speaker profile for one (lang, gender) slot, if any."""
    if not user:
        return None
    row = await fetchone(
        db,
        "SELECT * FROM voice_profiles WHERE user_id = ? AND lang = ? AND gender = ?",
        (user["id"], lang, gender),
    )
    return dict(row) if row else None


async def _load_profile(db, user: dict | None, lang: str = "ru", gender: str = "male") -> dict | None:
    return speaker.profile_for_synthesis(await _load_profile_row(db, user, lang, gender))


async def _load_slots(db, user: dict | None) -> dict[tuple[str, str], dict]:
    """Every (lang, gender) profile row of this operator, keyed by slot."""
    slots: dict[tuple[str, str], dict] = {}
    if not user:
        return slots
    rows = await fetchall(db, "SELECT * FROM voice_profiles WHERE user_id = ?", (user["id"],))
    for row in rows:
        item = dict(row)
        slots[(str(item.get("lang") or "ru"), str(item.get("gender") or "male"))] = item
    return slots


def _request_gender(voice: str | None, lang: str) -> str:
    """Gender implied by the selected voice; defaults to male like resolve_voice."""
    return tts.voice_gender(voice, lang) or "male"


async def _speaker_target(
    db, user: dict | None, voice: str | None, lang: str
) -> tuple[str | None, str, dict | None]:
    """Resolve a request voice to ``(engine voice, gender, speaker profile)``.

    A speaker token — the client's ``custom`` card or a ``preset_ru_male`` /
    ``ru_female`` slot id — means "speak with the operator's own speaker": the
    matching slot profile (rate, pitch, delivery instructions, clone id) is
    applied and the slot's engine voice is used, so the text the operator typed
    is really voiced by the speaker they picked.
    """
    wanted = "en" if str(lang or "ru").lower().startswith("en") else "ru"
    slot = tts.speaker_slot(voice, wanted)
    if slot is None:
        gender = _request_gender(voice, wanted)
        return voice, gender, await _load_profile(db, user, wanted, gender)

    slot_lang, slot_gender = slot
    profile = await _load_profile(db, user, slot_lang, slot_gender) if slot_gender else None
    if profile is None:
        # The generic "custom" card (or a slot without a saved profile): use the
        # slot that really holds a speaker, male first like resolve_voice.
        for candidate in ("male", "female"):
            found = await _load_profile(db, user, slot_lang, candidate)
            if found:
                profile, slot_gender = found, candidate
                break
    gender = slot_gender or "male"
    return tts.voice_key_from_gender(gender, slot_lang), gender, profile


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
    voice_key, _gender, profile = await _speaker_target(
        db, user, payload.voice, payload.lang
    )
    text = await _speakable(payload.text, payload.lang)
    return await _synthesize(
        text,
        voice_key,
        payload.rate,
        payload.pitch,
        payload.lang,
        payload.speed,
        style=payload.style or (profile or {}).get("style"),
        profile=profile,
        auto_breath=payload.auto_breath,
    )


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
    voice_key, _gender, profile = await _speaker_target(
        db, user, payload.voice, payload.lang
    )
    text = await _speakable(payload.text, payload.lang)
    return await _synthesize(
        text,
        voice_key,
        payload.rate,
        payload.pitch,
        payload.lang,
        payload.speed,
        style=payload.style or (profile or {}).get("style"),
        profile=profile,
        auto_breath=payload.auto_breath,
    )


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


# --------------------------------------------------------------------------- #
# Text editing and intonation: AI tools for the call opener field
# --------------------------------------------------------------------------- #
_TEXT_EDIT_PROMPT = (
    "Ты — корректор текста для речевого синтезатора. Исправь опечатки, "
    "раскрой числа и символы (₽ → рублей, % → процентов), замени англицизмы "
    "на русские эквиваленты. Убери эмодзи и лишнюю пунктуацию. "
    "Верни ТОЛЬКО исправленный текст, без пояснений, без кавычек, без лишних слов."
)

_TEXT_INTONATION_PROMPT = (
    "Ты — режиссёр живой речи для нейросетевого диктора. Расставь естественные "
    "речевые паузы, запятые, тире и интонационные связки. Строго: "
    "- НЕ используй заглавные буквы внутри слов; "
    "- НЕ ставь длинные '...' (троеточия); "
    "- НЕ добавляй лишних слов и пояснений; "
    "- Используй короткие паузы (запятые, тире) для естественного ритма речи; "
    "- Верни ТОЛЬКО исправленный текст, без кавычек, без пояснений."
)


@router.post("/text-edit")
@limiter.limit("20/minute")
async def text_edit(
    request: Request,
    body: dict,
    user: dict | None = Depends(get_optional_user),
) -> dict:
    """Fix typos, expand numbers/symbols in the call opening text."""
    text = (body.get("text") or "").strip()
    if not text or len(text) > tts.MAX_TEXT:
        return {"text": text}
    result = await model_router.chat(
        [
            {"role": "system", "content": _TEXT_EDIT_PROMPT},
            {"role": "user", "content": text},
        ],
        temperature=0.1,
        max_tokens=500,
    )
    return {"text": (result or text).strip()}


@router.post("/text-intonate")
@limiter.limit("20/minute")
async def text_intonate(
    request: Request,
    body: dict,
    user: dict | None = Depends(get_optional_user),
) -> dict:
    """Add natural speech pauses, commas, dashes and intonation links."""
    text = (body.get("text") or "").strip()
    if not text or len(text) > tts.MAX_TEXT:
        return {"text": text}
    result = await model_router.chat(
        [
            {"role": "system", "content": _TEXT_INTONATION_PROMPT},
            {"role": "user", "content": text},
        ],
        temperature=0.2,
        max_tokens=500,
    )
    return {"text": (result or text).strip()}


# --------------------------------------------------------------------------- #
# Live speaker direction: delivery presets, humanizer, reference sample
# --------------------------------------------------------------------------- #
_PROFILE_UPSERT = """
INSERT INTO voice_profiles(
    user_id, lang, gender, style, reference_path, reference_name, analysis_json,
    rate, pitch, speed, instructions, clone_voice_id, updated_at
) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
ON CONFLICT(user_id, lang, gender) DO UPDATE SET
    style = excluded.style,
    reference_path = excluded.reference_path,
    reference_name = excluded.reference_name,
    analysis_json = excluded.analysis_json,
    rate = excluded.rate,
    pitch = excluded.pitch,
    speed = excluded.speed,
    instructions = excluded.instructions,
    clone_voice_id = excluded.clone_voice_id,
    updated_at = excluded.updated_at
"""


def _elevenlabs_media(suffix: str) -> str:
    if suffix == ".wav":
        return "audio/wav"
    if suffix == ".ogg":
        return "audio/ogg"
    return "audio/mpeg"


async def _elevenlabs_clone(
    name: str, path: Path, existing_voice_id: str = ""
) -> tuple[str, str]:
    """Optional: create/update the Instant Voice Clone for one speaker slot.

    Returns ``(voice_id, error)``. A missing key, a plan limit or a network
    error never blocks the local profile: Polza still reproduces the measured
    pace and pitch, and the UI is told exactly what happened. When the slot
    already has a ``clone_voice_id`` the sample updates that voice instead of
    creating a duplicate.
    """
    key = tts.elevenlabs_api_key()
    if not key:
        return "", "ELEVENLABS_API_KEY не задан — клон не создан, манера подстроена локально"
    try:
        import httpx  # noqa: PLC0415 - optional network path

        media = _elevenlabs_media(path.suffix.lower())
        files = {"files": (path.name, path.read_bytes(), media)}
        data = {
            "name": (name or "AI.Voice reference")[:80],
            "description": "AI.Voice live speaker reference",
        }
        if existing_voice_id:
            url = f"https://api.elevenlabs.io/v1/voices/{existing_voice_id}/edit"
        else:
            url = "https://api.elevenlabs.io/v1/voices/add"
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(60.0, connect=10.0, write=30.0)
        ) as client:
            response = await client.post(
                url,
                headers={"xi-api-key": key},
                data=data,
                files=files,
            )
        if response.status_code in (200, 201):
            voice_id = str(response.json().get("voice_id") or "") or existing_voice_id
            return voice_id, ""
        return "", f"ElevenLabs HTTP {response.status_code}: {response.text[:160]}"
    except Exception as exc:  # noqa: BLE001 - cloning is optional
        log.warning("elevenlabs clone failed: %s", type(exc).__name__)
        return "", f"ElevenLabs недоступен: {type(exc).__name__}"


@router.get("/speaker-styles")
async def speaker_styles(
    user: dict | None = Depends(get_optional_user),
    db: aiosqlite.Connection = Depends(get_db),
):
    """Delivery presets + the four (lang, gender) speaker slots of this operator."""
    slots_rows = await _load_slots(db, user)
    slots: list[dict[str, object]] = []
    for lang, gender, label in SLOT_DEFS:
        profile = speaker.profile_payload(slots_rows.get((lang, gender)))
        slot_info: dict[str, object] = {
            "lang": lang,
            "gender": gender,
            "label": label,
            "profile": profile,
        }
        # Indicate if the slot has a built-in preset available
        preset_path = _preset_path(lang, gender)
        if preset_path:
            slot_info["preset_available"] = True
            slot_info["preset_name"] = _PRESET_NAMES.get(f"{lang}_{gender}", "Базовый образец")
            from ..config import settings
            slot_info["preset_url"] = (
                f"/api/voice/presets/{lang}_{gender}.wav"
            )
        else:
            slot_info["preset_available"] = False
        slots.append(slot_info)
    current_style = speaker.DEFAULT_STYLE
    if user:
        current_style = await get_setting(db, f"speaker_style:{user['id']}", speaker.DEFAULT_STYLE)
    current_style = speaker.normalize_style(current_style)
    return {
        "styles": speaker.style_catalog({"style": current_style}),
        "slots": slots,
        "style": current_style,
        "default": speaker.DEFAULT_STYLE,
        "auto_breath_default": True,
        "elevenlabs_ready": tts.elevenlabs_ready(),
        "engine": (
            "elevenlabs eleven_multilingual_v2 (клонированный голос) + "
            "polza openai/gpt-4o-mini-tts (verse/shimmer RU, ash/nova EN)"
        ),
    }


@router.post("/humanize-text")
@limiter.limit("40/minute;400/hour")
async def humanize_text(
    request: Request,
    payload: HumanizeRequest,
    user: dict | None = Depends(get_optional_user),
    db: aiosqlite.Connection = Depends(get_db),
):
    """Rewrite a dry script into live narrator markup.

    The rules engine always works (offline, no key); when Polza is available a
    light chat model polishes the wording, and its answer is accepted only
    after a strict fact/format check. The interface puts the result straight
    back into the editable text field.
    """
    result = await speaker.humanize_text(
        payload.text,
        payload.style,
        payload.lang,
        use_llm=payload.use_llm,
        auto_breath=payload.auto_breath,
        max_tokens=payload.max_tokens,
    )
    log.info(
        "humanize user=%s style=%s engine=%s chars=%s beats=%s",
        (user or {}).get("id", 0),
        payload.style,
        result.get("engine"),
        result.get("chars"),
        result.get("breaths"),
    )
    return {"ok": True, **result}


@router.post("/speaker-style")
@limiter.limit("60/minute")
async def set_speaker_style(
    request: Request,
    payload: SpeakerStyleRequest,
    user: dict = Depends(get_current_user),
    db: aiosqlite.Connection = Depends(get_db),
):
    """Persist the chosen delivery preset for this account."""
    style = speaker.normalize_style(payload.style)
    await execute(
        db,
        "INSERT INTO settings(key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (f"speaker_style:{user['id']}", style),
    )
    return {"ok": True, "style": style}


@router.post("/reference")
@limiter.limit("6/hour")
async def upload_reference(
    request: Request,
    file: UploadFile = File(...),
    style: str = Form(default="clone", pattern=r"^(live|manager|clone)$"),
    lang: str = Form(default="ru", pattern=r"^(ru|en)$"),
    gender: str = Form(default="male", pattern=r"^(male|female)$"),
    user: dict = Depends(get_current_user),
    db: aiosqlite.Connection = Depends(get_db),
):
    """Save a reference voice sample for one (lang, gender) slot.

    Only a real audio file is accepted (``.mp3`` / ``.wav`` / ``.ogg``); the
    measurement uses stdlib ``wave`` (WAV) or ffmpeg (MP3/OGG), never a neural
    model, so the 512 MB Render limit is safe. When ELEVENLABS_API_KEY is set
    the sample is also created/updated as an Instant Voice Clone.
    """
    if (lang, gender) not in SLOT_LABEL:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Неизвестный слот диктора")
    name = str(file.filename or "reference").strip()
    suffix = Path(name).suffix.lower()
    if suffix not in {".mp3", ".wav", ".ogg"}:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "Поддерживаются только .mp3, .wav и .ogg",
        )
    if (file.content_type or "").lower() not in {
        "audio/mpeg",
        "audio/mp3",
        "audio/wav",
        "audio/x-wav",
        "audio/wave",
        "audio/ogg",
        "audio/opus",
        "application/ogg",
        "application/octet-stream",
        "",
    }:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY, "Файл не похож на аудио"
        )
    data = await file.read(speaker.MAX_REFERENCE_BYTES + 1)
    if len(data) > speaker.MAX_REFERENCE_BYTES:
        raise HTTPException(
            status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            "Образец больше 8 МБ — загрузите короткий фрагмент 5–30 секунд",
        )
    if len(data) < 2048:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Файл пустой или слишком короткий")

    folder = speaker.reference_dir(user["id"])
    target = folder / f"reference_{lang}_{gender}{suffix}"
    target.write_bytes(data)

    try:
        analysis = await asyncio.to_thread(speaker.analyze_reference, target)
    except ValueError as exc:
        try:
            target.unlink(missing_ok=True)
        except OSError:
            pass
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - analysis must never crash the API
        log.warning("reference analysis failed: %s", type(exc).__name__)
        try:
            target.unlink(missing_ok=True)
        except OSError:
            pass
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "Не удалось проанализировать аудио — попробуйте WAV или короткий MP3",
        ) from exc

    profile = speaker.profile_from_analysis(analysis, style, lang)
    existing = await _load_profile_row(db, user, lang, gender)
    existing_clone_id = str((existing or {}).get("clone_voice_id") or "")
    label = SLOT_LABEL[(lang, gender)]
    clone_voice_id, clone_note = await _elevenlabs_clone(
        f"{label} · {Path(name).stem}", target, existing_clone_id
    )
    await execute(
        db,
        _PROFILE_UPSERT,
        (
            user["id"],
            lang,
            gender,
            profile["style"],
            str(target),
            name[:160],
            json.dumps(analysis, ensure_ascii=False),
            str(profile["rate"]),
            str(profile["pitch"]),
            float(profile["speed"]),
            str(profile["instructions"]),
            clone_voice_id,
            utcnow(),
        ),
    )
    row = await _load_profile_row(db, user, lang, gender)
    return {
        "ok": True,
        "lang": lang,
        "gender": gender,
        "profile": speaker.profile_payload(row),
        "analysis": analysis,
        "elevenlabs": {
            "ready": tts.elevenlabs_ready(),
            "cloned": bool(clone_voice_id),
            "voice_id": clone_voice_id,
            "note": clone_note,
        },
        "message": (
            f"Образец принят: темп ≈{analysis['tempo_wpm']} слов/мин, "
            f"тон ≈{analysis['pitch_hz']} Гц. Диктор подстроен под манеру."
        ),
    }


@router.get("/reference/audio")
async def reference_audio(
    user: dict = Depends(get_current_user),
    db: aiosqlite.Connection = Depends(get_db),
    lang: str = Query(default="ru", pattern=r"^(ru|en)$"),
    gender: str = Query(default="male", pattern=r"^(male|female)$"),
):
    """Play back the operator's reference sample or the built-in preset."""
    row = await _load_profile_row(db, user, lang, gender)
    path = Path(str((row or {}).get("reference_path") or ""))
    if row and path.is_file():
        media = _elevenlabs_media(path.suffix.lower())
        return FileResponse(path, media_type=media, filename=path.name)
    # Fall back to built-in preset if available
    preset = _preset_path(lang, gender)
    if preset is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Нет образца для этого слота")
    return FileResponse(preset, media_type="audio/wav", filename=preset.name)


@router.delete("/reference")
@limiter.limit("20/hour")
async def delete_reference(
    request: Request,
    user: dict = Depends(get_current_user),
    db: aiosqlite.Connection = Depends(get_db),
    lang: str = Query(default="ru", pattern=r"^(ru|en)$"),
    gender: str = Query(default="male", pattern=r"^(male|female)$"),
):
    """Forget one slot's uploaded sample and fall back to the live preset."""
    row = await _load_profile_row(db, user, lang, gender)
    if not row:
        return {"ok": True, "profile": None}
    saved = Path(str(row.get("reference_path") or ""))
    if saved.is_file():
        try:
            saved.unlink()
        except OSError:
            pass
    try:
        saved.parent.rmdir()
    except OSError:
        pass
    await execute(
        db,
        "UPDATE voice_profiles SET style = 'live', reference_path = '', "
        "reference_name = '', analysis_json = '', rate = '', pitch = '', "
        "speed = 1.0, instructions = '', clone_voice_id = '', updated_at = ? "
        "WHERE user_id = ? AND lang = ? AND gender = ?",
        (utcnow(), user["id"], lang, gender),
    )
    row = await _load_profile_row(db, user, lang, gender)
    return {"ok": True, "profile": speaker.profile_payload(row)}


@router.post("/select-preset")
@limiter.limit("20/minute")
async def select_preset(
    request: Request,
    user: dict = Depends(get_current_user),
    db: aiosqlite.Connection = Depends(get_db),
    lang: str = Query(default="ru", pattern=r"^(ru|en)$"),
    gender: str = Query(default="male", pattern=r"^(male|female)$"),
):
    """Analyze a built-in voice preset and set it as the active speaker profile.

    This reads the WAV file from static/voice_presets/, runs the same
    reference analysis as for uploaded samples (pitch, tempo, speech rate),
    and saves the profile so the TTS engine adapts to this speaker style.
    When ELEVENLABS_API_KEY is set, the preset is also cloned via Instant
    Voice Cloning for even higher quality.
    """
    preset = _preset_path(lang, gender)
    if preset is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Пресет не найден для этого слота")

    # Analyze the preset file
    try:
        analysis = await asyncio.to_thread(speaker.analyze_reference, preset)
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc
    except Exception as exc:
        log.warning("preset analysis failed: %s", type(exc).__name__)
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "Не удалось проанализировать встроенный образец",
        ) from exc

    style = "clone"
    profile = speaker.profile_from_analysis(analysis, style, lang)
    existing = await _load_profile_row(db, user, lang, gender)
    existing_clone_id = str((existing or {}).get("clone_voice_id") or "")
    label = SLOT_LABEL[(lang, gender)]
    clone_voice_id, clone_note = await _elevenlabs_clone(
        f"{label} · preset", preset, existing_clone_id
    )
    await execute(
        db,
        _PROFILE_UPSERT,
        (
            user["id"],
            lang,
            gender,
            profile["style"],
            str(preset),
            f"preset_{lang}_{gender}.wav",
            json.dumps(analysis, ensure_ascii=False),
            str(profile["rate"]),
            str(profile["pitch"]),
            float(profile["speed"]),
            str(profile["instructions"]),
            clone_voice_id,
            utcnow(),
        ),
    )
    row = await _load_profile_row(db, user, lang, gender)
    return {
        "ok": True,
        "lang": lang,
        "gender": gender,
        "profile": speaker.profile_payload(row),
        "analysis": analysis,
        "elevenlabs": {
            "ready": tts.elevenlabs_ready(),
            "cloned": bool(clone_voice_id),
            "voice_id": clone_voice_id,
            "note": clone_note,
        },
        "message": (
            f"Пресет «{_PRESET_NAMES.get(f'{lang}_{gender}', 'диктор')}»: "
            f"темп ≈{analysis['tempo_wpm']} слов/мин, тон ≈{analysis['pitch_hz']} Гц. "
            f"Голос подстроен под диктора."
        ),
    }


@router.post("/reset-voiceover")
@limiter.limit("10/minute")
async def reset_voiceover(
    request: Request,
    user: dict = Depends(get_current_user),
    db: aiosqlite.Connection = Depends(get_db),
):
    """Reset all four speaker slots back to their default TTS voices.

    Deletes any uploaded or preset-based profiles and clears
    ElevenLabs clone references. After this call every TTS request uses
    the standard Polza.ai / edge-tts voices.
    """
    for lang, gender, _ in SLOT_DEFS:
        row = await _load_profile_row(db, user, lang, gender)
        if not row:
            continue
        saved = Path(str(row.get("reference_path") or ""))
        if saved.is_file():
            try:
                saved.unlink()
            except OSError:
                pass
        try:
            saved.parent.rmdir()
        except OSError:
            pass
        await execute(
            db,
            "UPDATE voice_profiles SET style = 'live', reference_path = '', "
            "reference_name = '', analysis_json = '', rate = '', pitch = '', "
            "speed = 1.0, instructions = '', clone_voice_id = '', updated_at = ? "
            "WHERE user_id = ? AND lang = ? AND gender = ?",
            (utcnow(), user["id"], lang, gender),
        )
    return {
        "ok": True,
        "message": "Все голоса дикторов сброшены до стандартных TTS-голосов.",
    }
