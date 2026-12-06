"""Speech output: Polza.ai `openai/gpt-4o-mini-tts`, then free edge-tts.

Primary engine for both languages is Polza.ai:
POST https://polza.ai/api/v1/audio/speech with
`Authorization: Bearer <POLZA_API_KEY>` and JSON
`{model: "openai/gpt-4o-mini-tts", input, voice, instructions}`.
The male voice is `verse` / `ash`, the female voice is `shimmer` / `nova`
(Russian / English respectively — the most lively, young and natural OpenAI
voices); the instruction asks for a calm, warm and
maximally natural delivery — a real human on a normal phone call. The response
may be either a JSON object with a base64 `audio` field or a raw binary MP3
stream — both are handled here.

The free `edge-tts` network stays as the automatic reserve, so a missing key,
a network error, an empty stream or an unexpected payload never silences the
product:
`ru-RU-DmitryNeural` (Евгений, мужской) / `ru-RU-SvetlanaNeural` (Ксения,
женский) at +4% pace for Russian, and the existing ElevenLabs / Kokoro-ONNX /
edge-tts chain for English.

Before synthesis `normalize_ru_speech` rewrites money, percent, brand names and
Latin abbreviations into natural Russian words, drops emoji/markdown/slashes,
turns long dashes into comma pauses and removes duplicated sentences, so no
symbol, emoji or repeated answer is ever voiced.
Voice previews are never cached on disk: every request is a fresh render
served with Cache-Control: no-store.

Output: WAV from the model or MP3 from the network, transcoded once to MP3
through the bundled ffmpeg (imageio-ffmpeg). Without ffmpeg the WAV bytes are
served as audio/wav.
"""
from __future__ import annotations

import asyncio
import base64
import importlib.util
import io
import json
import logging
import os
import re
import shutil
import subprocess
import threading
import time
import wave
from collections import OrderedDict
from pathlib import Path

import numpy as np

from ..config import settings

log = logging.getLogger("voiceai.tts")

try:  # pragma: no cover - free fallback for English only
    import edge_tts
except Exception as exc:  # noqa: BLE001 - any import failure means "no edge fallback"
    edge_tts = None
    log.warning("edge-tts is unavailable: %s", exc)

RU_DEFAULT_SPEAKER = "eugene"
# Russian delivery: native Edge neural voice, lively 1.05x pace, no pitch shift.
RU_RATE = "+5%"
# Native Russian Edge neural speakers: the only Russian engines in the product.
RU_MALE_VOICE = "ru-RU-DmitryNeural"
RU_FEMALE_VOICE = "ru-RU-SvetlanaNeural"
RU_SAMPLE_RATE = 24000
EN_SPEED = 1.0

# Optional Fish Audio voice clone: used only when the key and the sample exist.
FISH_API_URL = "https://api.fish.audio/v1/tts"
FISH_MODEL = os.getenv("FISH_AUDIO_MODEL", "speech-1.6").strip() or "speech-1.6"
FISH_REFERENCE_ID = os.getenv("FISH_AUDIO_REFERENCE_ID", "").strip()
MY_VOICE_PATH = Path(__file__).resolve().parents[3] / "my_voice.mp3"
FISH_TIMEOUT = 30.0

# ElevenLabs is the primary voice engine for both languages. `trust_env=True`
# lets httpx pick up the Windows system proxy / browser VPN automatically.
# Everything here is resolved at import time from d_voice_app/.env or from the
# cloud process environment (Render), so the studio voice turns on by simply
# setting ELEVENLABS_API_KEY — no code change needed.
ELEVENLABS_API_URL = "https://api.elevenlabs.io/v1/text-to-speech"
# eleven_multilingual_v2: the most natural RU/EN delivery ElevenLabs offers.
ELEVENLABS_MODEL_DEFAULT = "eleven_multilingual_v2"
# Older flash/turbo models left over from a previous deploy are upgraded
# automatically, otherwise a stale dashboard variable would keep the studio
# voice on the weaker model forever.
_LEGACY_ELEVENLABS_MODELS = {
    "eleven_flash_v2",
    "eleven_flash_v2_5",
    "eleven_turbo_v2",
    "eleven_turbo_v2_5",
    "eleven_monolingual_v1",
}


def _resolve_elevenlabs_model() -> str:
    for raw in (os.getenv("ELEVENLABS_MODEL", ""), settings.elevenlabs_model):
        value = raw.strip()
        if not value:
            continue
        if value in _LEGACY_ELEVENLABS_MODELS:
            log.warning(
                "ELEVENLABS_MODEL=%s is legacy; using %s instead",
                value,
                ELEVENLABS_MODEL_DEFAULT,
            )
            return ELEVENLABS_MODEL_DEFAULT
        return value
    return ELEVENLABS_MODEL_DEFAULT


ELEVENLABS_MODEL = _resolve_elevenlabs_model()
ELEVENLABS_TIMEOUT = 30.0
# English default pair: Chris (natural, live, conversational male without a
# robotic accent) and Jessica (bright, clearly articulated, expressive female).
# Both are standard ElevenLabs voices available to a free API key, so the
# studio voice works without any paid voice-library subscription.
ELEVENLABS_VOICES_EN: dict[str, str] = {
    "male": (os.getenv("ELEVENLABS_VOICE_MALE", "").strip()
             or settings.elevenlabs_voice_male.strip()
             or "iP95p4xoKVk53GoZ742B"),  # Chris
    "female": (os.getenv("ELEVENLABS_VOICE_FEMALE", "").strip()
               or settings.elevenlabs_voice_female.strip()
               or "cgSgspJ2msm6clMCkdW9"),  # Jessica
}
# Russian uses the same two free-tier archetypes, overridable per Render
# Environment variable: Chris for a live male host, Jessica for a bright,
# expressive female delivery. Both stay articulate in multilingual Russian.
ELEVENLABS_VOICES_RU: dict[str, str] = {
    "male": (os.getenv("ELEVENLABS_VOICE_RU_MALE", "").strip()
             or "iP95p4xoKVk53GoZ742B"),  # Chris
    "female": (os.getenv("ELEVENLABS_VOICE_RU_FEMALE", "").strip()
               or "cgSgspJ2msm6clMCkdW9"),  # Jessica
}
# Backwards-compatible alias: the English pair used to be the global default.
ELEVENLABS_VOICES: dict[str, str] = ELEVENLABS_VOICES_EN
# Stale dashboard/`.env` variables from the earlier Adam/Charlotte deploy are
# upgraded automatically; otherwise an old Environment value would silently
# keep the previous voices on the free key forever.
_LEGACY_ELEVENLABS_VOICES = {
    "pNInz6obpgDQGcFmaJgB": ("iP95p4xoKVk53GoZ742B", "Chris"),
    "XB0fDUnXU5powFXDhCwa": ("cgSgspJ2msm6clMCkdW9", "Jessica"),
}
for _pool in (ELEVENLABS_VOICES_EN, ELEVENLABS_VOICES_RU):
    for _gender, _voice_id in list(_pool.items()):
        _replacement = _LEGACY_ELEVENLABS_VOICES.get(_voice_id)
        if _replacement is not None:
            log.warning(
                "ElevenLabs voice %s is legacy; using %s (%s) instead",
                _voice_id,
                _replacement[1],
                _replacement[0],
            )
            _pool[_gender] = _replacement[0]
# One exact cloned Voice ID (ELEVENLABS_VOICE_ID) overrides both presets.
ELEVENLABS_VOICE_OVERRIDE = (
    os.getenv("ELEVENLABS_VOICE_ID", "").strip() or settings.elevenlabs_voice_id.strip()
)
# One live-human profile for both languages. A low stability (0.38) keeps
# natural pitch movement without slurring, 0.35 style adds real emotional
# colour, and speaker boost keeps the manager present on a phone call. Each
# value can be tuned from the Render dashboard without a redeploy of the code.
def _env_float(name: str, default: float, low: float = 0.0, high: float = 1.0) -> float:
    try:
        value = float((os.getenv(name, "") or "").strip() or default)
    except (TypeError, ValueError):
        value = default
    return max(low, min(high, value))


ELEVENLABS_SETTINGS: dict[str, object] = {
    "stability": _env_float("ELEVENLABS_STABILITY", 0.38),
    "similarity_boost": _env_float("ELEVENLABS_SIMILARITY_BOOST", 0.82),
    "style": _env_float("ELEVENLABS_STYLE", 0.35),
    "use_speaker_boost": True,
}
# Russian shares the exact same live profile.
ELEVENLABS_SETTINGS_RU: dict[str, object] = dict(ELEVENLABS_SETTINGS)
# Bumped whenever the engine or its settings change: stale preview MP3s that
# were produced by the old edge-tts fallback are regenerated instead of served.
ELEVENLABS_ENGINE_TAG = (
    f"{ELEVENLABS_MODEL}-{'1' if ELEVENLABS_VOICE_OVERRIDE else '0'}"
    f"-en{ELEVENLABS_VOICES_EN['male']}/{ELEVENLABS_VOICES_EN['female']}"
    f"-ru{ELEVENLABS_VOICES_RU['male']}/{ELEVENLABS_VOICES_RU['female']}"
    f"-s{ELEVENLABS_SETTINGS_RU['stability']}-{ELEVENLABS_SETTINGS_RU['style']}"
)
logger = log  # explicit name for error reporting below
_last_elevenlabs_error = ""


def elevenlabs_last_error() -> str:
    """Last ElevenLabs failure (status + body) for diagnostics; never the key."""
    return _last_elevenlabs_error


def elevenlabs_api_key() -> str:
    """The key exactly as the cloud env provides it, with no stray whitespace.

    Render dashboard paste-ins often carry a trailing newline, spaces or
    surrounding quotes; all of those are stripped here, so a valid key is never
    silently ignored. Settings (d_voice_app/.env) is the fallback source.
    """
    raw = os.getenv("ELEVENLABS_API_KEY", "")
    if not raw.strip():
        raw = settings.elevenlabs_api_key
    key = raw.strip().strip('"').strip("'").strip()
    return key.replace("\n", "").replace("\r", "").replace("\t", "").strip("\ufeff")


def elevenlabs_ready() -> bool:
    return bool(elevenlabs_api_key())


def _elevenlabs_lang(preset: dict[str, str] | None) -> str:
    """Language of a voice preset; unknown presets behave like English."""
    return "en" if str((preset or {}).get("lang") or "en").lower().startswith("en") else "ru"


def elevenlabs_voice_id(preset: dict[str, str] | None = None) -> str:
    """Explicit cloned voice wins, otherwise the language pair by gender.

    Both languages resolve to Adam (male) / Charlotte (female).
    """
    requested = str((preset or {}).get("elevenlabs_voice_id") or "").strip()
    if requested:
        return requested
    if ELEVENLABS_VOICE_OVERRIDE:
        return ELEVENLABS_VOICE_OVERRIDE
    gender = "female" if str((preset or {}).get("gender") or "male") == "female" else "male"
    pool = ELEVENLABS_VOICES_EN if _elevenlabs_lang(preset) == "en" else ELEVENLABS_VOICES_RU
    return pool[gender]


def elevenlabs_voice_settings(preset: dict[str, str] | None = None) -> dict[str, object]:
    """Both languages share the live-human delivery profile."""
    source = ELEVENLABS_SETTINGS_RU if _elevenlabs_lang(preset) == "ru" else ELEVENLABS_SETTINGS
    return dict(source)


# --------------------------------------------------------------------------- #
# Polza.ai TTS — primary voice engine for RU and EN
# --------------------------------------------------------------------------- #
POLZA_TTS_URL = "https://polza.ai/api/v1/audio/speech"
POLZA_TTS_MODEL = settings.polza_tts_model.strip() or "openai/gpt-4o-mini-tts"
# Russian: male -> verse, female -> shimmer. English: male -> ash, female -> nova.
# gpt-4o-mini-tts exposes per-language voice pools; each is overridable from the
# dashboard environment.
POLZA_TTS_VOICES_RU: dict[str, str] = {
    "male": settings.polza_tts_voice_male.strip() or "verse",
    "female": settings.polza_tts_voice_female.strip() or "shimmer",
}
POLZA_TTS_VOICES_EN: dict[str, str] = {
    "male": settings.polza_tts_voice_male_en.strip() or "ash",
    "female": settings.polza_tts_voice_female_en.strip() or "nova",
}
# Backwards-compatible alias: the Russian pair used to be the global default.
POLZA_TTS_VOICES: dict[str, str] = POLZA_TTS_VOICES_RU
POLZA_TTS_INSTRUCTIONS: dict[str, str] = {
    "ru": (
        "Говори как живой, бодрый и искренне заинтересованный парень в реальном "
        "телефонном разговоре! Делай выразительные интонационные подъёмы на "
        "вопросах, короткие запятые и тире вместо долгих пауз, выделяй голосом "
        "важные слова, говори с лёгкой улыбкой и живым темпом, абсолютно без "
        "монотонности диктора или робота."
    ),
    "en": (
        "Speak like an energetic, warm, and genuinely engaged human on a real "
        "phone call! Use natural pitch rises on questions, short comma and dash "
        "beats instead of long pauses, and vocal emphasis—never sound like a "
        "flat audiobook reader."
    ),
}
# Individual per-voice instructions for each of the 5 OpenAI gpt-4o-mini-tts
# voices. Each one adds a unique directing layer: breathing, smiling, pitch
# contour, musical pauses — making every render sound like a different human.
POLZA_PER_VOICE_INSTRUCTIONS: dict[str, dict[str, str]] = {
    # verse — male RU (lively young host, slight smile, natural breathing)
    "verse": {
        "ru": (
            "Ты — живой, энергичный молодой человек с искренней улыбкой в голосе. "
            "Дыши естественно: на запятых делай короткий вдох, на точках — "
            "чуть более глубокий. Интонация плавно понижается к концу утверждения, "
            "никогда не взлетает вверх на точке. На вопросах — мягкий подъём тона. "
            "Слова 'конечно', 'отлично', 'здорово' произноси с лёгкой теплотой. "
            "Без заглавных букв внутри слов, без длинных пауз, без монотонности."
        ),
        "en": (
            "You are a lively, warm young man with a genuine smile in your voice. "
            "Breathe naturally: a short inhale at commas, deeper at periods. "
            "Pitch falls gently at statement ends, rises softly on questions. "
            "Say 'great', 'absolutely', 'wonderful' with light warmth. "
            "No capitals inside words, no long pauses, no flat delivery."
        ),
    },
    # shimmer — female RU (bright, caring, conversational)
    "shimmer": {
        "ru": (
            "Ты — тёплая, заботливая девушка, говоришь мягко и доброжелательно, "
            "как внимательный оператор службы поддержки. Лёгкое дыхание на паузах, "
            "интонация плавная с мягким понижением в конце фразы. "
            "На запятых — естественная пауза для вдоха. "
            "Слова 'пожалуйста', 'спасибо', 'хорошо' звучат с тёплой улыбкой. "
            "Никакой монотонности, никаких длинных '...', только живая естественная речь."
        ),
        "en": (
            "You are a warm, caring woman speaking softly and kindly like a "
            "thoughtful customer service representative. Gentle breathing at pauses, "
            "smooth pitch with a soft fall at phrase ends. "
            "Natural pause at commas for breath. "
            "'Please', 'thank you', 'alright' carry a warm smile. "
            "No flatness, no long '...', just lively natural speech."
        ),
    },
    # ash — male EN (confident, professional, conversational)
    "ash": {
        "ru": (
            "Ты — уверенный, профессиональный мужчина, говоришь энергично и "
            "доверительно, как опытный менеджер по продажам. "
            "Короткие логические паузы на тире и запятых. "
            "В конце утверждений — естественное понижение тона, на вопросах — "
            "мягкий подъём. Лёгкая улыбка в голосе на словах 'отлично', 'договорились'. "
            "Без металлического звучания, без монотонного перечисления."
        ),
        "en": (
            "You are a confident, professional man speaking energetically and "
            "trustworthily like an experienced sales manager. "
            "Short logical pauses at dashes and commas. "
            "Natural pitch fall at statement ends, soft rise on questions. "
            "A light smile in your voice on 'excellent', 'agreed'. "
            "No metallic ring, no monotonous listing."
        ),
    },
    # nova — female EN (bright, articulate, expressive)
    "nova": {
        "ru": (
            "Ты — яркая, артистичная девушка с выразительной интонацией. "
            "Говоришь чётко, но тепло. Любишь делать небольшие паузы перед "
            "важными словами для привлечения внимания. "
            "Интонация живая и разнообразная: на вопросах тон поднимается, "
            "на утверждениях мягко опускается. Естественное дыхание на запятых. "
            "Без тараторения, без длинных пауз."
        ),
        "en": (
            "You are a bright, articulate woman with expressive intonation. "
            "You speak clearly yet warmly. Small pauses before key words "
            "draw attention. Intonation is lively and varied: pitch rises "
            "on questions, gently falls on statements. Natural breath at commas. "
            "No rushing, no long pauses."
        ),
    },
    # eugene — male RU fallback (calm, grounded, reassuring)
    "eugene": {
        "ru": (
            "Ты — спокойный, уверенный мужчина средних лет. Говоришь размеренно, "
            "с чувством достоинства и лёгкой доброжелательностью. "
            "Паузы на тире и запятых — ровно столько, чтобы слушатель успел "
            "осмыслить сказанное. В конце предложения тон понижается естественно. "
            "На вопросах — умеренный подъём, без наигранности. "
            "Твой голос внушает доверие."
        ),
        "en": (
            "You are a calm, confident middle-aged man. You speak measuredly, "
            "with dignity and gentle goodwill. Pauses at dashes and commas are "
            "just long enough for the listener to absorb. "
            "Pitch falls naturally at sentence ends. Questions have a moderate "
            "rise without affectation. Your voice inspires trust."
        ),
    },
}
# Timeouts for POST /audio/speech. `gpt-4o-mini-tts` answers `200 OK` fast but
# then keeps the socket open 10-35 s while it renders the MP3, so a 30 s read
# limit aborted a stream that was already being produced (httpx.ReadTimeout).
# read=90 s covers a long phrase with margin; connect/write/pool stay short.
POLZA_TTS_CONNECT_TIMEOUT = 10.0
POLZA_TTS_READ_TIMEOUT = max(90.0, float(settings.polza_tts_timeout or 0))
POLZA_TTS_WRITE_TIMEOUT = 15.0
POLZA_TTS_POOL_TIMEOUT = 10.0


def _polza_http_timeout():
    """httpx timeout object for the Polza.ai TTS request (90 s read)."""
    import httpx  # noqa: PLC0415 - optional network path

    return httpx.Timeout(
        connect=POLZA_TTS_CONNECT_TIMEOUT,
        read=POLZA_TTS_READ_TIMEOUT,
        write=POLZA_TTS_WRITE_TIMEOUT,
        pool=POLZA_TTS_POOL_TIMEOUT,
    )
# Bumped with the engine: a phrase rendered by edge-tts must not be served
# after Polza.ai becomes available (and vice versa).
POLZA_TTS_ENGINE_TAG = (
    f"polza:{POLZA_TTS_MODEL}"
    f":ru{POLZA_TTS_VOICES_RU['male']}/{POLZA_TTS_VOICES_RU['female']}"
    f":en{POLZA_TTS_VOICES_EN['male']}/{POLZA_TTS_VOICES_EN['female']}"
)
_last_polza_tts_error = ""


def polza_tts_last_error() -> str:
    """Last Polza.ai TTS failure (status + body) for diagnostics; no key."""
    return _last_polza_tts_error


def polza_tts_api_key() -> str:
    """POLZA_API_KEY with stray quotes/newlines stripped (dashboard paste-ins)."""
    raw = os.getenv("POLZA_API_KEY", "")
    if not raw.strip():
        raw = settings.polza_api_key
    key = raw.strip().strip('"').strip("'").strip()
    return key.replace("\n", "").replace("\r", "").replace("\t", "").strip("\ufeff")


def polza_tts_ready() -> bool:
    return bool(polza_tts_api_key())


def _polza_lang(preset: dict[str, str] | None) -> str:
    return "en" if str((preset or {}).get("lang") or "ru").lower().startswith("en") else "ru"


def polza_tts_voice(preset: dict[str, str] | None = None) -> str:
    """OpenAI voice name for this preset: per-language pool by gender.

    Russian uses ``verse``/``shimmer``; English uses ``ash``/``nova``.
    """
    gender = "female" if str((preset or {}).get("gender") or "male") == "female" else "male"
    pool = POLZA_TTS_VOICES_EN if _polza_lang(preset) == "en" else POLZA_TTS_VOICES_RU
    return pool[gender]


def _polza_voice_for(preset: dict[str, str] | None) -> str:
    """Exact OpenAI voice name actually sent to Polza for this preset."""
    return polza_tts_voice(preset)


def _polza_speech_text(text: str, lang: str) -> str:
    """Final cleanup for the Polza request: symbols become spoken words."""
    value = text or ""
    if lang == "en":
        value = value.replace("AI.Voice", "AI Voice")
        value = re.sub(r"\s*%\s*", " percent ", value)
        value = re.sub(r"\s*₽\s*", " rubles ", value)
    else:
        value = value.replace("AI.Voice", "Эй-Ай Войс")
        value = value.replace("WhatsApp", "Вотсап").replace("Telegram", "Телеграм")
        value = re.sub(r"\s*₽\s*", " рублей ", value)
        value = re.sub(r"\s*%\s*", " процентов ", value)
    value = re.sub(r"\s{2,}", " ", value)
    value = re.sub(r"\s+([,.;:!?])", r"\1", value)
    return value.strip()


# Every base64 envelope Polza.ai / OpenAI-compatible speech endpoints are known
# to answer with: {"audio": "..."}, {"data": [{"b64_json": "..."}]},
# {"audio_base64": "..."} or a plain {"base64": "..."} string.
_POLZA_B64_KEYS: tuple[str, ...] = (
    "audio",
    "b64_json",
    "audio_base64",
    "base64",
    "audioContent",
    "audio_content",
)
_POLZA_NESTED_KEYS: tuple[str, ...] = ("data", "result", "output", "response", "choices")


def _extract_audio_b64(data: object) -> str:
    """Find the base64 audio string in common Polza JSON envelopes.

    Handles the flat form `{"audio": "<base64>"}` and the OpenAI-style
    `{"data": [{"b64_json": "<base64>"}]}` (also nested `result`/`output`),
    which is what the audio/speech endpoint actually returns in practice.
    """
    if isinstance(data, dict):
        for key in _POLZA_B64_KEYS:
            value = data.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
        for key in _POLZA_NESTED_KEYS:
            if key in data:
                found = _extract_audio_b64(data.get(key))
                if found:
                    return found
    elif isinstance(data, list):
        for item in data:
            found = _extract_audio_b64(item)
            if found:
                return found
    return ""


def _polza_audio_bytes(response: object) -> bytes:
    """Return MP3 bytes from a JSON `audio` base64 field or a binary stream."""
    content_type = str(getattr(response, "headers", {}).get("content-type", "")).lower()
    body = bytes(getattr(response, "content", b"") or b"")
    looks_json = "json" in content_type or body.lstrip()[:1] in (b"{", b"[")
    if not looks_json:
        return body
    try:
        data = response.json()  # type: ignore[attr-defined]
    except Exception as exc:  # noqa: BLE001 - malformed payload -> fallback
        raise TtsUnavailable("Polza TTS вернул некорректный JSON") from exc
    encoded = _extract_audio_b64(data)
    if not encoded:
        raise TtsUnavailable("Polza TTS JSON без поля audio")
    if encoded.startswith("data:") and "," in encoded:
        encoded = encoded.split(",", 1)[1]
    try:
        return base64.b64decode(encoded)
    except Exception as exc:  # noqa: BLE001 - invalid base64 -> fallback
        raise TtsUnavailable("Polza TTS вернул невалидный base64") from exc


async def _polza_tts_speech(text: str, preset: dict[str, str], lang: str) -> bytes:
    """Polza.ai `openai/gpt-4o-mini-tts` — primary voice for RU and EN.

    POST https://polza.ai/api/v1/audio/speech
        Authorization: Bearer <POLZA_API_KEY>
        {model, input, voice, instructions}
    Accepts either {"audio": "<base64 mp3>"} or a raw binary MP3 stream.
    One attempt per call; the caller degrades to edge-tts on any failure.
    """
    global _last_polza_tts_error
    key = polza_tts_api_key()
    if not key:
        raise TtsUnavailable("POLZA_API_KEY не задан")
    import httpx  # noqa: PLC0415 - optional network path

    voice = polza_tts_voice(preset)
    # Per-voice directing instructions: if the voice has its own layer, use it;
    # otherwise fall back to the general language instruction.
    voice_style = (preset or {}).get("instructions") or ""
    if not voice_style:
        per_voice = POLZA_PER_VOICE_INSTRUCTIONS.get(voice, {})
        voice_style = per_voice.get(lang, POLZA_TTS_INSTRUCTIONS[lang])
    payload = {
        "model": POLZA_TTS_MODEL,
        "input": _polza_speech_text(text, lang),
        "voice": voice,
        "response_format": "mp3",
        # A light 1.05x keeps a lively conversational tempo instead of a slow
        # audiobook read; the expressive style is carried through `instructions`.
        "speed": 1.05,
        "instructions": voice_style,
    }
    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
        "Accept": "audio/mpeg",
    }
    try:
        async with httpx.AsyncClient(trust_env=True, timeout=_polza_http_timeout()) as client:
            response = await client.post(POLZA_TTS_URL, json=payload, headers=headers)
    except Exception as exc:  # noqa: BLE001 - network/timeout -> edge reserve
        _last_polza_tts_error = f"{type(exc).__name__}: {exc}"[:300]
        log.warning("Polza TTS error %s: %s", type(exc).__name__, exc)
        print(f"[polza-tts] network error: {type(exc).__name__}: {exc}", flush=True)
        raise TtsUnavailable(f"Polza TTS network error: {type(exc).__name__}") from exc
    print(
        f"[polza-tts] HTTP {response.status_code} model={POLZA_TTS_MODEL} "
        f"voice={voice} lang={lang} content-type="
        f"{response.headers.get('content-type', '')} bytes={len(response.content or b'')}",
        flush=True,
    )
    if response.status_code != 200:
        _last_polza_tts_error = f"HTTP {response.status_code}: {response.text[:200]}"
        log.warning("Polza TTS error %s: %s", response.status_code, response.text[:200])
        raise TtsUnavailable(f"Polza TTS HTTP {response.status_code}: {response.text[:200]}")
    try:
        audio = _polza_audio_bytes(response)
    except TtsUnavailable as exc:
        _last_polza_tts_error = str(exc)[:300]
        log.warning("Polza TTS payload error: %s", exc)
        print(f"[polza-tts] payload error: {exc}", flush=True)
        raise
    if len(audio) <= 256:
        _last_polza_tts_error = f"HTTP 200: empty audio ({len(audio)} bytes)"
        log.warning("Polza TTS error 200: empty audio (%s bytes)", len(audio))
        print(f"[polza-tts] empty audio: {len(audio)} bytes", flush=True)
        raise TtsUnavailable("Polza TTS вернул пустой аудиопоток")
    _last_polza_tts_error = ""
    print(f"[polza-tts] ok mp3 bytes={len(audio)}", flush=True)
    log.info(
        "Polza TTS ok model=%s voice=%s lang=%s chars=%s bytes=%s",
        POLZA_TTS_MODEL,
        voice,
        lang,
        len(text),
        len(audio),
    )
    return audio


# Kokoro-ONNX English voices shipped in the local model file.
KOKORO_EN_VOICES: dict[str, dict[str, str]] = {
    "am_michael": {
        "label": "Michael",
        "gender": "male",
        "accent": "US",
        "edge": "en-US-AndrewMultilingualNeural",
        "hint": "уверенный американский мужской",
        "lang_code": "en-us",
    },
    "af_heart": {
        "label": "Heart",
        "gender": "female",
        "accent": "US",
        "edge": "en-US-EmmaMultilingualNeural",
        "hint": "тёплый живой американский женский",
        "lang_code": "en-us",
    },
    "liam": {
        "label": "Liam",
        "gender": "male",
        "accent": "US",
        "edge": "en-US-ChristopherNeural",
        "hint": "уверенный американский мужской — студийный",
        "lang_code": "en-us",
    },
    "chloe": {
        "label": "Chloe",
        "gender": "female",
        "accent": "US",
        "edge": "en-US-JennyNeural",
        "hint": "тёплый живой американский женский — студийный",
        "lang_code": "en-us",
    },
}
EN_DEFAULT_BY_GENDER: dict[str, str] = {"male": "am_michael", "female": "af_heart"}
EN_VOICE_IDS: dict[str, str] = {
    "male": KOKORO_EN_VOICES["am_michael"]["edge"],
    "female": KOKORO_EN_VOICES["af_heart"]["edge"],
}
_EN_VOICE_LABELS: dict[str, str] = {"male": "Michael", "female": "Heart"}

KOKORO_MODEL_PATH = settings.root_dir / "models" / "kokoro-v1.0.onnx"
KOKORO_VOICES_PATH = settings.root_dir / "models" / "voices-v1.0.bin"
_kokoro_gap_cache = ""

TTS_INSTRUCTION = (
    "Голос: основной движок — Polza.ai openai/gpt-4o-mini-tts (RU: verse — мужской, "
    "shimmer — женский; EN: ash — мужской, nova — женский; живой темп 1.05x) через "
    "https://polza.ai/api/v1/audio/speech; при ошибке автоматически включается "
    "бесплатный Edge TTS ru-RU-DmitryNeural (мужской) / "
    "ru-RU-SvetlanaNeural (женский) с темпом +5%; текст проходит "
    "normalize_ru_speech. Английский — тот же Polza-движок; при загруженном "
    "образце и заданном ELEVENLABS_API_KEY озвучка идёт клонированным голосом "
    "eleven_multilingual_v2."
)
TTS_INSTRUCTION_EN = "Primary: Polza.ai openai/gpt-4o-mini-tts; reserve: Kokoro / edge-tts."

_RU_VOICE_DEFS: dict[str, dict[str, str]] = {
    "eugene": {
        "id": "eugene",
        "edge": RU_MALE_VOICE,
        "label": "Евгений",
        "gender": "male",
        "lang": "ru",
        "hint": "Мужской, уверенный — холодные звонки и продажи",
        "rate": RU_RATE,
        "pitch": "+0Hz",
    },
    "xenia": {
        "id": "xenia",
        "edge": RU_FEMALE_VOICE,
        "label": "Ксения",
        "gender": "female",
        "lang": "ru",
        "hint": "Женский, мягкий — входящие звонки и сервис",
        "rate": RU_RATE,
        "pitch": "+0Hz",
    },
    "artem": {
        "id": "artem",
        "edge": "ru-RU-DmitryNeural",
        "label": "Артём",
        "gender": "male",
        "lang": "ru",
        "hint": "Мужской, энергичный — студийный голос для конференций",
        "rate": RU_RATE,
        "pitch": "+0Hz",
    },
    "alina": {
        "id": "alina",
        "edge": "ru-RU-SvetlanaNeural",
        "label": "Алина",
        "gender": "female",
        "lang": "ru",
        "hint": "Женский, тёплый — студийный голос для презентаций",
        "rate": RU_RATE,
        "pitch": "+0Hz",
    },
}

VOICES: dict[str, dict[str, str]] = {
    **_RU_VOICE_DEFS,
    **{
        voice_id: {
            "id": voice_id,
            "edge": meta["edge"],
            "label": meta["label"],
            "gender": meta["gender"],
            "lang": "en",
            "hint": f"{meta['accent']} · {meta['hint']}",
            "rate": "0%",
            "pitch": "-2Hz",
        }
        for voice_id, meta in KOKORO_EN_VOICES.items()
    },
}

FILLERS: tuple[str, ...] = ("Угу.", "Смотрите.", "Понял вас.", "Хорошо.", "Да, конечно.")
MAX_TEXT = 900
_CACHE_LIMIT = 100
_cache: OrderedDict[tuple[str, ...], tuple[bytes, str, str, str]] = OrderedDict()

# edge-tts is only an optional English fallback; serialise and space requests.
ATTEMPT_TIMEOUT = 12.0
MIN_INTERVAL = 1.0
_synth_lock: asyncio.Lock | None = None
_last_request_at = 0.0

VOICE_CATALOG_PATH = Path(__file__).resolve().parents[2] / "voices_catalog.json"
PREVIEW_DIR = settings.root_dir / "client" / "audio_previews"
DEFAULT_SPEED = 1.05
MIN_SPEED = 0.8
MAX_SPEED = 1.45
PAUSE_TRIM_ENABLED = False
_voice_catalog_cache: dict[str, object] = {"mtime": 0.0, "data": None}

_ENGINE_LOCK = threading.Lock()
_engine_cache: dict[str, object] = {}


# --------------------------------------------------------------------------- #
# voice catalog
# --------------------------------------------------------------------------- #
def load_voice_catalog() -> dict[str, object]:
    """Read backend/voices_catalog.json, reloading only when the file changes."""
    global _voice_catalog_cache
    try:
        mtime = VOICE_CATALOG_PATH.stat().st_mtime
    except OSError:
        return {"default": "adam", "voices": []}
    if _voice_catalog_cache["data"] is not None and _voice_catalog_cache["mtime"] == mtime:
        return _voice_catalog_cache["data"]  # type: ignore[return-value]
    try:
        data = json.loads(VOICE_CATALOG_PATH.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not isinstance(data.get("voices"), list):
            raise ValueError("bad catalog shape")
    except (OSError, ValueError) as exc:
        log.warning("voice catalog is unavailable: %s", type(exc).__name__)
        return {"default": "adam", "voices": []}
    _voice_catalog_cache = {"mtime": mtime, "data": data}
    return data


def catalog_voices(lang: str | None = None) -> list[dict[str, object]]:
    data = load_voice_catalog()
    if lang in {"ru", "en"}:
        items = data.get(lang)
        if isinstance(items, list):
            return list(items)
    return list(data.get("voices") or [])


def catalog_default(lang: str = "ru") -> str:
    value = load_voice_catalog().get("default")
    if isinstance(value, dict):
        return str(value.get(lang) or value.get("ru") or RU_DEFAULT_SPEAKER)
    return str(value or RU_DEFAULT_SPEAKER)


def catalog_entry(raw: str | None, lang: str | None = None) -> dict[str, object] | None:
    value = (raw or "").strip()
    if not value:
        return None
    pools: list[list[dict[str, object]]] = []
    if lang in {"ru", "en"}:
        pools.append(catalog_voices(lang))
    pools.append(catalog_voices())
    seen: set[int] = set()
    for pool in pools:
        for item in pool:
            if id(item) in seen:
                continue
            seen.add(id(item))
            if value in {item.get("key"), item.get("reference_id"), item.get("title")}:
                return item
    return None


def preview_path(voice_key: str, speed: float | None = None, lang: str = "ru") -> Path:
    safe = re.sub(r"[^a-z0-9_-]", "", (voice_key or "").lower()) or "voice"
    if speed is None:
        return PREVIEW_DIR / f"{safe}.mp3"
    speed_tag = f"{float(speed):.2f}".replace(".", "p")
    lang_tag = "_en" if str(lang or "ru").startswith("en") else ""
    return PREVIEW_DIR / f"{safe}_{speed_tag}{lang_tag}.mp3"


# --------------------------------------------------------------------------- #
# legacy configuration hooks (kept as no-ops so the admin API keeps working)
# --------------------------------------------------------------------------- #
class TtsUnavailable(Exception):
    """No voice engine could synthesize the phrase."""


class TtsInputError(ValueError):
    """Text is empty or too long."""


def _ffmpeg_exe() -> str:
    try:
        import imageio_ffmpeg  # type: ignore

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:  # noqa: BLE001 - optional binary
        return shutil.which("ffmpeg") or ""


def _wav_bytes(samples: np.ndarray, sample_rate: int = RU_SAMPLE_RATE) -> bytes:
    mono = np.clip(samples, -1.0, 1.0)
    pcm = (mono * 32767.0).astype("<i2")
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(sample_rate)
        handle.writeframes(pcm.tobytes())
    return buffer.getvalue()


def _to_mp3(wav: bytes, speed: float = 1.0, bitrate: str = "128k") -> bytes:
    """Transcode WAV -> MP3 (and apply speed via atempo in the same pass).

    ``bitrate`` is 128k for normal mode and 64k for the eco mode.
    """
    exe = _ffmpeg_exe()
    if not exe:
        return b""
    filters: list[str] = []
    if abs(float(speed or 1.0) - 1.0) > 0.02:
        filters.append(f"atempo={max(0.5, min(2.0, float(speed))):.3f}")
    command = [exe, "-hide_banner", "-loglevel", "error", "-f", "wav", "-i", "pipe:0"]
    if filters:
        command += ["-filter:a", ",".join(filters)]
    command += ["-ac", "1", "-ar", "48000", "-b:a", bitrate, "-f", "mp3", "pipe:1"]
    try:
        result = subprocess.run(command, input=wav, capture_output=True, timeout=120)
    except (OSError, subprocess.SubprocessError) as exc:
        log.warning("mp3 transcode failed: %s", type(exc).__name__)
        return b""
    if result.returncode == 0 and len(result.stdout) > 1024:
        return result.stdout
    log.warning("mp3 transcode returned code=%s", result.returncode)
    return b""


def _kokoro_gap_check() -> str:
    """Empty string when Kokoro-ONNX can run locally, otherwise the reason."""
    global _kokoro_gap_cache
    if _kokoro_gap_cache:
        return _kokoro_gap_cache
    if importlib.util.find_spec("kokoro_onnx") is None:
        _kokoro_gap_cache = "kokoro-onnx is not installed"
    elif not KOKORO_MODEL_PATH.is_file() or not KOKORO_VOICES_PATH.is_file():
        _kokoro_gap_cache = f"missing weights in {KOKORO_MODEL_PATH.parent}"
    else:
        _kokoro_gap_cache = ""
    return _kokoro_gap_cache


def _kokoro_speech_sync(text: str, voice_id: str, speed: float) -> bytes:
    """Kokoro-ONNX English synthesis on CPU."""
    from kokoro_onnx import Kokoro  # noqa: PLC0415 - optional dependency

    kokoro = _engine_cache.get("kokoro")
    if kokoro is None:
        kokoro = Kokoro(str(KOKORO_MODEL_PATH), str(KOKORO_VOICES_PATH))
        _engine_cache["kokoro"] = kokoro
    meta = KOKORO_EN_VOICES.get(voice_id, KOKORO_EN_VOICES["am_michael"])
    samples, sample_rate = kokoro.create(
        text,
        voice=voice_id,
        speed=float(speed),
        lang=meta.get("lang_code", "en-us"),
    )
    return _wav_bytes(np.asarray(samples, dtype=np.float32).reshape(-1), int(sample_rate))


async def _edge_stream(text: str, voice_id: str, rate: str = "+0%", pitch: str | None = None) -> bytes:
    if edge_tts is None:
        raise TtsUnavailable("edge-tts не установлен на сервере")
    kwargs: dict[str, str] = {"rate": rate}
    if pitch:
        kwargs["pitch"] = pitch
    communicate = edge_tts.Communicate(text, voice=voice_id, **kwargs)
    buffer = bytearray()
    async for chunk in communicate.stream():
        if chunk.get("type") == "audio" and chunk.get("data"):
            buffer.extend(chunk["data"])
    if not buffer:
        raise TtsUnavailable("Сервис озвучки вернул пустой ответ")
    return bytes(buffer)


def _edge_stream_sync(text: str, voice_id: str, rate: str = "+0%", pitch: str | None = None) -> bytes:
    return asyncio.run(_edge_stream(text, voice_id, rate, pitch))


async def _edge_speech_rate(
    text: str, voice_id: str, rate: str, pitch: str | None = None
) -> bytes:
    """One throttled edge-tts request with a single retry on empty audio."""
    global _synth_lock, _last_request_at
    if edge_tts is None:
        raise TtsUnavailable("edge-tts не установлен на сервере")
    if _synth_lock is None:
        _synth_lock = asyncio.Lock()
    async with _synth_lock:
        wait = MIN_INTERVAL - (time.monotonic() - _last_request_at)
        if wait > 0:
            await asyncio.sleep(wait)
        _last_request_at = time.monotonic()
        last_error: Exception | None = None
        # The free endpoint occasionally answers NoAudioReceived for a single
        # request; one immediate retry fixes that without touching the voice.
        for _attempt in range(2):
            try:
                return await asyncio.wait_for(
                    asyncio.to_thread(_edge_stream_sync, text, voice_id, rate, pitch),
                    timeout=ATTEMPT_TIMEOUT,
                )
            except (TtsUnavailable, asyncio.TimeoutError, Exception) as exc:  # noqa: BLE001
                last_error = exc
                await asyncio.sleep(0.35)
        raise last_error or TtsUnavailable("edge-tts недоступен")


async def _edge_speech(text: str, voice_id: str, speed: float = EN_SPEED) -> bytes:
    """English backup voice: the caller's speed becomes the edge-tts rate."""
    rate = f"{round((float(speed or EN_SPEED) - 1.0) * 100):+d}%"
    return await _edge_speech_rate(text, voice_id, rate)


async def _elevenlabs_speech(text: str, preset: dict[str, str]) -> bytes:
    """ElevenLabs `eleven_multilingual_v2` studio voice for RU and EN.

    POST https://api.elevenlabs.io/v1/text-to-speech/{voice_id}
        header xi-api-key: <ELEVENLABS_API_KEY>
        body   {text, model_id, voice_settings}
    One attempt per call; the caller degrades to edge-tts on any failure.
    """
    global _last_elevenlabs_error
    key = elevenlabs_api_key()
    if not key:
        logger.warning("ElevenLabs skipped: ELEVENLABS_API_KEY is empty on this host")
        raise TtsUnavailable("ELEVENLABS_API_KEY не задан")
    import httpx  # noqa: PLC0415 - optional network path

    voice_id = elevenlabs_voice_id(preset)
    url = f"{ELEVENLABS_API_URL}/{voice_id}"
    payload = {
        "text": text,
        "model_id": ELEVENLABS_MODEL,
        "voice_settings": elevenlabs_voice_settings(preset),
    }
    headers = {
        "xi-api-key": key,
        "Content-Type": "application/json",
        "Accept": "audio/mpeg",
    }
    try:
        async with httpx.AsyncClient(trust_env=True, timeout=ELEVENLABS_TIMEOUT) as client:
            resp = await client.post(url, json=payload, headers=headers)
    except Exception as exc:  # noqa: BLE001 - network/timeout: report loudly, then degrade
        _last_elevenlabs_error = f"{type(exc).__name__}: {exc}"[:300]
        logger.warning(f"ElevenLabs error {type(exc).__name__}: {exc} (url={url})")
        raise TtsUnavailable(f"ElevenLabs network error: {type(exc).__name__}") from exc
    if resp.status_code != 200:
        _last_elevenlabs_error = f"HTTP {resp.status_code}: {resp.text[:200]}"
        logger.warning(f"ElevenLabs error {resp.status_code}: {resp.text[:200]}")
        raise TtsUnavailable(f"ElevenLabs HTTP {resp.status_code}: {resp.text[:200]}")
    if len(resp.content) <= 1024:
        _last_elevenlabs_error = f"HTTP 200: empty audio ({len(resp.content)} bytes)"
        logger.warning(
            f"ElevenLabs error 200: empty audio ({len(resp.content)} bytes) url={url}"
        )
        raise TtsUnavailable("ElevenLabs вернул пустой аудиопоток")
    _last_elevenlabs_error = ""
    logger.info(
        "ElevenLabs ok model=%s voice=%s chars=%s bytes=%s",
        ELEVENLABS_MODEL,
        voice_id,
        len(text),
        len(resp.content),
    )
    return resp.content


async def _fish_speech(text: str) -> bytes:
    """Clone the owner's voice through Fish Audio (only when configured)."""
    key = os.getenv("FISH_API_KEY", "").strip()
    if not key:
        raise TtsUnavailable("FISH_API_KEY не задан")
    if not MY_VOICE_PATH.is_file():
        raise TtsUnavailable(f"нет файла {MY_VOICE_PATH.name}")
    import httpx  # noqa: PLC0415 - optional network path

    body: dict[str, object] = {"text": text, "format": "mp3", "mp3_bitrate": 128}
    if FISH_REFERENCE_ID:
        body["reference_id"] = FISH_REFERENCE_ID
    else:
        body["references"] = [
            {
                "audio": base64.b64encode(MY_VOICE_PATH.read_bytes()).decode("ascii"),
                "text": "",
            }
        ]
    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
        "model": FISH_MODEL,
    }
    async with httpx.AsyncClient(timeout=FISH_TIMEOUT) as client:
        response = await client.post(FISH_API_URL, json=body, headers=headers)
    if response.status_code != 200 or len(response.content) <= 1024:
        raise TtsUnavailable(f"Fish Audio вернул HTTP {response.status_code}")
    return response.content


# --------------------------------------------------------------------------- #
# text + voice helpers
# --------------------------------------------------------------------------- #
_GENDER_VOICE_KEYS: dict[str, dict[str, str]] = {
    "ru": {"male": "eugene", "female": "xenia"},
    "en": {"male": "am_michael", "female": "af_heart"},
}
_MALE_TOKENS = {"male", "m", "man", "men", "мужской", "муж", "мужчина"}
_FEMALE_TOKENS = {"female", "f", "woman", "women", "женский", "жен", "женщина"}

# The client shows the operator's own speaker (an uploaded sample or a copied
# built-in preset) as a "custom" voice card and can also address a speaker slot
# directly. Those tokens are not TTS engine names: they resolve to the slot's
# engine voice plus the persisted speaker profile.
SPEAKER_TOKEN_ALIASES: frozenset[str] = frozenset(
    {
        "custom",
        "my_voice",
        "myvoice",
        "my voice",
        "my_speaker",
        "active_speaker",
        "speaker",
        "clone_speaker",
    }
)
_SLOT_TOKEN_RE = re.compile(r"^(?:preset_)?(?P<lang>ru|en)_(?P<gender>male|female)$")


def speaker_slot(raw: str | None, lang: str = "ru") -> tuple[str, str] | None:
    """``(lang, gender)`` speaker slot addressed by `raw`, else ``None``.

    ``ru_male`` and ``preset_en_female`` name one slot explicitly. The generic
    ``custom`` card carries no gender: it resolves to the request language with
    an empty gender, and the caller picks the slot that really holds a speaker
    (male by default).
    """
    token = str(raw or "").strip().lower()
    if not token:
        return None
    match = _SLOT_TOKEN_RE.match(token)
    if match:
        return match.group("lang"), match.group("gender")
    if token in SPEAKER_TOKEN_ALIASES:
        return ("en" if str(lang or "ru").lower().startswith("en") else "ru"), ""
    return None


def is_speaker_voice(raw: str | None) -> bool:
    """True for the ``custom`` card and for ``preset_<lang>_<gender>`` slots."""
    return speaker_slot(raw) is not None


def speaker_voice_key(raw: str | None, lang: str = "ru") -> str | None:
    """Engine voice of the speaker slot addressed by `raw` (``None`` if not one)."""
    slot = speaker_slot(raw, lang)
    if slot is None:
        return None
    return _GENDER_VOICE_KEYS[slot[0]][slot[1] or "male"]


def voice_allowed(raw: str | None) -> bool:
    """True when the TTS engine can really speak with `raw` (empty = default).

    Accepts catalog keys and ids, Polza.ai voice ids, the ``male`` / ``female``
    tokens and the client's speaker tokens (``custom`` plus the
    ``preset_<lang>_<gender>`` / ``<lang>_<gender>`` slot ids).
    """
    value = str(raw or "").strip()
    if not value:
        return True
    if value in VOICES:
        return True
    token = value.lower()
    if token in _MALE_TOKENS or token in _FEMALE_TOKENS:
        return True
    if is_speaker_voice(value):
        return True
    known = {str(voice.get("id") or "").lower() for voice in VOICES.values()}
    known |= {str(voice.get("polza") or "").lower() for voice in VOICES.values()}
    known |= {str(item).lower() for item in POLZA_TTS_VOICES_RU.values()}
    known |= {str(item).lower() for item in POLZA_TTS_VOICES_EN.values()}
    if token in known:
        return True
    return any(str(item.get("key") or "").lower() == token for item in catalog_voices())


def resolve_voice(raw: str | None, lang: str = "ru") -> dict[str, str]:
    value = (raw or "").strip()
    wanted = "en" if (lang or "ru").lower().startswith("en") else "ru"
    slot_voice = speaker_voice_key(value, wanted)
    if slot_voice is not None:
        # "custom" / "ru_male" / "preset_en_female": speak with the slot's own
        # engine voice; the router applies the persisted speaker profile.
        value = slot_voice
    entry = catalog_entry(value)
    if entry is not None:
        gender = str(entry.get("gender") or "male")
        preset = {
            "key": str(entry.get("key") or "adam"),
            "id": (
                str(entry.get("key") or "")
                if wanted == "en"
                else ("xenia" if gender == "female" else "eugene")
            ),
            "label": str(entry.get("title") or "AI.Voice"),
            "gender": gender,
            "lang": wanted,
            "hint": str(entry.get("description") or ""),
            "rate": "0%",
            "pitch": "-2Hz",
        }
        if wanted == "ru":
            preset["edge"] = VOICES["xenia" if gender == "female" else "eugene"]["edge"]
    elif value in VOICES:
        preset = {"key": value, **VOICES[value]}
    else:
        preset = None
        for key, voice in VOICES.items():
            if value.lower() in {voice["id"].lower(), key}:
                preset = {"key": key, **voice}
                break
        if preset is None:
            if not value:
                entry = catalog_entry(catalog_default(wanted))
                if entry is not None:
                    return resolve_voice(str(entry.get("key")), wanted)
            preset = {"key": "eugene", **VOICES["eugene"]}

    if wanted == "en":
        gender = preset.get("gender", "male")
        default_id = EN_DEFAULT_BY_GENDER.get(gender, "am_michael")
        current = str(preset.get("id") or "")
        kokoro_id = current if current in KOKORO_EN_VOICES else default_id
        meta = KOKORO_EN_VOICES[kokoro_id]
        preset = {
            **preset,
            "lang": "en",
            "id": kokoro_id,
            "edge": meta["edge"],
            "label": meta["label"] if current not in KOKORO_EN_VOICES else preset.get("label", meta["label"]),
            "hint": preset.get("hint") or f"{meta['accent']} · {meta['hint']}",
        }
    return preset


def _percent(raw: str | int | float | None, default: str, low: int, high: int) -> str:
    if raw is None or raw == "":
        return default
    if isinstance(raw, (int, float)):
        value = float(raw)
    else:
        text = str(raw).strip().replace(",", ".").rstrip("%")
        try:
            value = float(text)
        except ValueError:
            return default
        if value and abs(value) < 2:
            value = (value - 1) * 100
    value = max(low, min(high, value))
    return f"{value:+.0f}%"


def _hz(raw: str | int | float | None, default: str, low: int = -40, high: int = 40) -> str:
    if raw is None or raw == "":
        return default
    if isinstance(raw, (int, float)):
        value = float(raw)
    else:
        text = str(raw).strip().replace(",", ".").removesuffix("Hz").strip()
        try:
            value = float(text)
        except ValueError:
            return default
    value = max(low, min(high, value))
    return f"{value:+.0f}Hz"


# --------------------------------------------------------------------------- #
# Central TTS entrypoint: every audio route of the product ends up here
# --------------------------------------------------------------------------- #
def voice_key_from_gender(value: str | None, lang: str = "ru") -> str | None:
    """Map `male` / `female` (also RU words) to a catalog voice key."""
    token = str(value or "").strip().lower()
    pool = _GENDER_VOICE_KEYS["en" if str(lang or "ru").lower().startswith("en") else "ru"]
    if token in _MALE_TOKENS:
        return pool["male"]
    if token in _FEMALE_TOKENS:
        return pool["female"]
    return None


def voice_gender(voice: str | None, lang: str = "ru") -> str:
    """Resolve a voice key/token to its gender (``male`` / ``female``).

    Used to pick the matching ``(lang, gender)`` speaker slot for a TTS request.
    An empty or unknown value falls back to ``male``, mirroring ``resolve_voice``.
    """
    value = str(voice or "").strip()
    if value:
        token = value.lower()
        if token in _FEMALE_TOKENS:
            return "female"
        if token in _MALE_TOKENS:
            return "male"
        try:
            preset = resolve_voice(value, lang)
            return str(preset.get("gender") or "male")
        except Exception:  # noqa: BLE001 - gender is a soft hint only
            return "male"
    return "male"


async def synthesize_speech(
    text: str,
    voice_gender: str | None = None,
    lang: str = "ru",
    speed: float | None = None,
    *,
    voice: str | None = None,
    rate: str | int | float | None = None,
    pitch: str | int | float | None = None,
    fresh: bool = False,
    style: str | None = None,
    profile: dict | None = None,
    auto_breath: bool = False,
) -> tuple[bytes, dict[str, str]]:
    """THE single TTS entrypoint for every audio endpoint of the product.

    `/api/voice/tts`, `/api/tts`, `/api/voice/preview/{voice_key}`,
    `/api/voice/preview`, `/api/tts/preview` and therefore every call and chat
    line in the web / Windows / Android builds all land here.

    `voice_gender` accepts `male` / `female` (also Russian words, also a
    catalog voice key such as `eugene` / `xenia`); an empty value keeps the
    default voice for the language.

    Polza.ai `openai/gpt-4o-mini-tts` (`verse`/`shimmer` for RU, `ash`/`nova`
    for EN) is tried first — or the ElevenLabs cloned voice when this slot has
    one; only a real failure (missing key, network, HTTP, empty or malformed
    payload) is logged and degraded to the free edge-tts reserve.

    `fresh=True` (voice previews) bypasses the in-memory render cache, so every
    click really asks the engine again, exactly as the UI promises.
    """
    wanted = "en" if str(lang or "ru").lower().startswith("en") else "ru"
    raw = voice if voice is not None else voice_gender
    if raw is None or not str(raw).strip():
        chosen: str | None = None
    else:
        chosen = voice_key_from_gender(str(raw), wanted) or str(raw).strip()
    return await synthesize(
        text,
        voice=chosen,
        rate=rate,
        pitch=pitch,
        lang=wanted,
        speed=speed,
        fresh=fresh,
        style=style,
        profile=profile,
        auto_breath=auto_breath,
    )


async def synthesize_polza(
    text: str,
    *,
    voice: str | None = None,
    lang: str = "ru",
    speed: float | None = None,
) -> tuple[bytes, dict[str, str]]:
    """Strict Polza.ai-only synthesis: no fallback to edge-tts.

    Kept for diagnostics and admin tooling. The public audio routes all use
    `synthesize_speech`, which tries Polza.ai first and only degrades to
    edge-tts after a real, logged failure.
    """
    if not polza_tts_ready():
        raise TtsUnavailable("POLZA_API_KEY не задан")
    preset = resolve_voice(voice, lang)
    wanted = "en" if str(preset.get("lang") or "ru").startswith("en") else "ru"
    base_text = prepare_speech_text(clean_text(text), wanted) or clean_text(text)
    spoken = normalize_ru_speech(base_text) if wanted == "ru" else base_text
    if not spoken.strip(" .,;:!?"):
        raise TtsInputError("Пустой текст для озвучки")
    speed_value = max(
        MIN_SPEED,
        min(MAX_SPEED, float(speed or (EN_SPEED if wanted == "en" else DEFAULT_SPEED))),
    )
    audio = await _polza_tts_speech(spoken, preset, wanted)
    return audio, {
        "voice": preset.get("id", ""),
        "voice_key": preset["key"],
        "rate": RU_RATE if wanted == "ru" else _percent(None, preset["rate"], -30, 60),
        "pitch": "+0Hz" if wanted == "ru" else _hz(None, preset["pitch"]),
        "speed": f"{speed_value:.2f}",
        "cached": "0",
        "provider": "polza",
        "model": POLZA_TTS_MODEL,
        "polza_voice": _polza_voice_for(preset),
        "mime": "audio/mpeg",
    }


_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def clean_text(raw: str) -> str:
    """Strip control characters only; the spoken phrase stays whole."""
    text = _CONTROL_RE.sub("", str(raw or "")).strip()
    if not text:
        raise TtsInputError("Пустой текст для озвучки")
    return text


# Characters that must never reach the synthesizer: markdown bullets, list
# markers, dividers, typographic dashes, brackets and stray quote marks are
# silently dropped (they would otherwise be spelled out or turned into an odd
# pause). Apostrophes and hyphens stay inside words: "don't", "e-mail".
_SPEAK_DROP_RE = re.compile(r"[\*#_\\|•·—–―~^`<>\[\]{}]")
# Dotted Latin abbreviations (AI.Voice, B2B.Platform) are joined by a space so
# eleven_multilingual_v2 reads them with a clean English accent instead of a
# letter-by-letter reading or a voiced "точка". Only a dot with no space after
# it is joined: "AI. Voice" is handled explicitly above, while a real sentence
# end ("AI Voice. Got two minutes") keeps its pause.
_ABBREV_DOT_RE = re.compile(r"(?<=[A-Za-z0-9])\.(?=[A-Za-z])")
# Sentence-final dots become commas: a dot would be swallowed anyway, a comma
# keeps the same natural pause without ever voicing a "точка".
_SENTENCE_DOT_RE = re.compile(r"(?<!\d)\.(?!\d)")
# Column-number dots between digits are a decimal separator.
_DECIMAL_DOT_RE = re.compile(r"(?<=\d)\.(?=\d)")
# Dangling colons/semicolons of a heading are removed with their line tail.
_HEADING_COLON_RE = re.compile(r"(?m)[ \t]*[:;]+[ \t]*$")
_SLASH_RE = re.compile(r"\s*/\s*")
_SPACES_RE = re.compile(r"[ \t]{2,}")
_COMMA_RUN_RE = re.compile(r"\s*[,;:]\s*(?=[,;:])")
_SPACE_BEFORE_PUNCT_RE = re.compile(r"\s+([,;:!?])")
_EMPTY_PUNCT_RE = re.compile(r"^[\s,;:]+")


def prepare_speech_text(raw: str, lang: str = "ru") -> str:
    """Turn arbitrary UI text into clean spoken text for both languages.

    English words stay in Latin script, so `eleven_multilingual_v2` pronounces
    them with a natural English accent instead of a Russian letter-by-letter
    reading (`AI.Voice` / `AI. Voice` become `AI Voice`). Dots, bullets,
    dashes, underscores, slashes and other symbols are never voiced: an
    ellipsis becomes a natural comma pause, sentence dots become commas,
    decimal dots become decimal commas in Russian, dangling colons of
    headings disappear, and in Russian `₽` / `%` / `2ГИС` are spoken as
    `рублей` / `процентов` / `два гис`.
    """
    text = str(raw or "")
    if not text.strip():
        return ""
    russian = not str(lang or "ru").lower().startswith("en")

    # Normalise invisible / typographic whitespace before anything else.
    text = (
        text.replace("\u00a0", " ")
        .replace("\u202f", " ")
        .replace("\u2009", " ")
        .replace("\u200b", "")
        .replace("\ufeff", "")
        .replace("«", " ").replace("»", " ")
        .replace("\u201c", " ").replace("\u201d", " ").replace("\u201e", " ")
    )
    # Brand name: a dot here must never be voiced as "точка" — keep the Latin
    # words so the model reads "AI Voice" with a clean English accent.
    text = re.sub(r"(?i)\bAI\s*\.\s*Voice\b", "AI Voice", text)
    # Ellipsis (and repeated dots) is a pause, not three "точки".
    text = re.sub(r"\.{2,}", ", ", text).replace("…", ", ")
    # Currency / percent / brand names are spoken as words (RU delivery).
    if russian:
        text = re.sub(r"\s*₽", " рублей", text)
        text = re.sub(r"(\d)\s*%", r"\1 процентов", text)
        text = re.sub(r"\s*%", " процентов", text)
        text = re.sub(r"(?i)2\s*гис", "два гис", text)
        text = text.replace("№", " номер ")
        text = re.sub(r"(?i)\bт\.\s*д\.", " так далее ", text)
        text = re.sub(r"(?i)\bт\.\s*п\.", " тому подобное ", text)
        # Russian thousands separator is a dot ("1.000"): drop it before the
        # decimal rule so the number is read as one thousand, not one point zero.
        text = re.sub(r"(?<=\d)\.(?=\d{3}(?!\d))", "", text)
        # Russian decimal separator is a comma, so no "точка" is ever read.
        text = _DECIMAL_DOT_RE.sub(",", text)
    else:
        text = re.sub(r"\s*%", " percent", text)
        text = re.sub(r"\s*₽", " rubles", text)
    # Dangling heading colons/semicolons are dropped before dot conversion.
    text = _HEADING_COLON_RE.sub("", text)
    # AI.Voice -> AI Voice (Latin-only dotted abbreviations).
    text = _ABBREV_DOT_RE.sub(" ", text)
    # A lowercase word followed by a Latin word ends a sentence: comma pause.
    text = re.sub(r"(?<=[a-z])\.(?=\s*[A-Za-z])", ", ", text)
    # Markdown / bullet / divider symbols are never spoken.
    text = _SPEAK_DROP_RE.sub(" ", text)
    text = _SLASH_RE.sub(", ", text)
    # Remaining sentence dots become commas so no period is ever voiced.
    text = _SENTENCE_DOT_RE.sub(", ", text)
    # Tidy the punctuation we just produced.
    text = _SPACE_BEFORE_PUNCT_RE.sub(r"\1", text)
    text = _COMMA_RUN_RE.sub("", text)
    text = re.sub(r",\s*,+", ", ", text)
    text = re.sub(r"([!?])[,\s]*\1+", r"\1", text)
    text = _SPACES_RE.sub(" ", text)
    lines = [_EMPTY_PUNCT_RE.sub("", line).strip() for line in text.splitlines()]
    text = " ".join(line for line in lines if line)
    # A dangling dot/colon at the very end of a heading never survives.
    text = re.sub(r"(?m)[ \t]*[.:;]+[ \t]*$", "", text)
    text = re.sub(r"\s+([,;:!?])", r"\1", text)
    return text.strip(" ,;:")


# --------------------------------------------------------------------------- #
# Russian speech normalizer
# --------------------------------------------------------------------------- #
# Everything below turns arbitrary product text into something the native
# Russian Edge voice can read without a single accent slip, a voiced symbol or
# a spelled-out emoji. Applied only to Russian (`lang="ru"`).
_RU_SPOKEN_REPLACEMENTS: tuple[tuple[re.Pattern[str], str], ...] = (
    # Brand names first: the dot in "AI.Voice" must never be read as "точка".
    (re.compile(r"(?i)\bAI\s*\.\s*Voice\b"), "Эй-Ай Войс"),
    (re.compile(r"(?i)\bAI\s+Voice\b"), "Эй-Ай Войс"),
    (re.compile(r"(?i)\bWhats\s*App\b"), "Вотсап"),
    (re.compile(r"(?i)\bTelegram\b"), "Телеграм"),
    (re.compile(r"(?i)\bТелеграмм\b"), "Телеграм"),
    # Latin abbreviations spelled the Russian way (no English accent).
    (re.compile(r"(?i)\bCRM\b"), "цэ-эр-эм"),
    (re.compile(r"(?i)\bAPI\b"), "апи"),
    (re.compile(r"(?i)\bIT\b"), "ай-ти"),
    # Money, percent, numbers-with-signs.
    (re.compile(r"\s*₽"), " рублей"),
    (re.compile(r"\s*€"), " евро"),
    (re.compile(r"\s*\$"), " долларов"),
    (re.compile(r"\s*%"), " процентов"),
    (re.compile(r"№"), " номер "),
)
# Emoji, pictographs, dingbats, flags, variation selectors and zero-width
# joiners: never spoken, always removed.
_EMOJI_RE = re.compile(
    "["
    "\U0001F000-\U0001FAFF"  # emoji, symbols, pictographs, transport, flags
    "\U00002600-\U000027BF"  # misc symbols + dingbats
    "\U00002B00-\U00002BFF"  # arrows/stars
    "\U0000FE00-\U0000FE0F"  # variation selectors
    "\U0000E000-\U0000F8FF"  # private use
    "\u200d\u20e3\u203c\u2049\u2122\u2139"
    "]+"
)
# Markdown / UI noise that must not be voiced at all.
_RU_NOISE_RE = re.compile(r"[\*#_\\|•·~^`<>\[\]{}«»\u201c\u201d\u201e]")
# A long dash is a natural pause, not a dash spoken aloud.
_RU_DASH_RE = re.compile(r"\s*[\u2014\u2013\u2015]\s*")
_RU_SLASH_RE = re.compile(r"\s*/\s*")
_RU_SPACE_RE = re.compile(r"[ \t]{2,}")
_RU_EMPTY_PUNCT_RE = re.compile(r"^[\s,;:.!?-]+")
_RU_TRAILING_PUNCT_RE = re.compile(r"[\s,;:-]+$")
_RU_DUP_PUNCT_RE = re.compile(r"([,;:])(?:\s*[,;:])+")
_RU_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?…])\s+")


def _ru_signature(part: str) -> str:
    """Comparison key for duplicate detection: letters and digits only."""
    return re.sub(r"[^0-9a-zа-яё]+", "", part.lower())


def _ru_dedupe(text: str) -> str:
    """Drop duplicated sentences and duplicated adjacent clauses.

    The assistant sometimes repeats its own answer ("Здравствуйте,
    здравствуйте, ..."), and a repeated sentence sounds like a broken line.
    Only immediately adjacent duplicates are removed, so intentional
    repetition across paragraphs is preserved.
    """
    sentences: list[str] = []
    previous = ""
    for raw_part in _RU_SENTENCE_SPLIT_RE.split(text):
        part = raw_part.strip()
        if not part:
            continue
        signature = _ru_signature(part)
        if signature and signature == previous:
            continue
        # Clause-level dedupe inside one sentence ("да, да, конечно").
        clauses = [chunk.strip() for chunk in part.split(",")]
        kept: list[str] = []
        last_clause = ""
        for clause in clauses:
            clause_signature = _ru_signature(clause)
            if (
                clause_signature
                and len(clause_signature) >= 5
                and clause_signature == last_clause
            ):
                continue
            kept.append(clause)
            if clause_signature:
                last_clause = clause_signature
        merged = ", ".join(chunk for chunk in kept if chunk)
        if merged:
            sentences.append(merged)
            previous = _ru_signature(merged)
    # Join with a comma pause: a period is never voiced by the Russian voice.
    return ", ".join(sentences)


def normalize_ru_speech(text: str) -> str:
    """Prepare Russian text for the native Edge neural voice.

    Guarantees the synthesizer never sees a symbol, an emoji, a Latin
    abbreviation it would mangle or a duplicated answer:

    * `₽` → `рублей`, `%` → `процентов`, `WhatsApp` → `Вотсап`,
      `Telegram` → `Телеграм`, `AI.Voice` → `Эй-Ай Войс`, `CRM` → `цэ-эр-эм`,
      `IT` → `ай-ти`, `API` → `апи`;
    * emoji, `*`, `#`, `/`, backticks and similar UI noise are removed;
    * a long dash `—` becomes a natural comma pause;
    * duplicated sentences / adjacent clauses are dropped once.

    The result is punctuation-clean, so the voice reads it with a natural
    Russian accent and correct pauses.
    """
    value = str(text or "")
    if not value.strip():
        return ""

    # Invisible / typographic whitespace and quotes.
    value = (
        value.replace("\u00a0", " ")
        .replace("\u202f", " ")
        .replace("\u2009", " ")
        .replace("\u200b", "")
        .replace("\ufeff", "")
        .replace("«", " ")
        .replace("»", " ")
    )
    # Emoji and pictographs are never spoken.
    value = _EMOJI_RE.sub(" ", value)
    # Ellipsis is a pause, not three "точки".
    value = re.sub(r"\.{2,}", ", ", value).replace("…", ", ")
    # Brand names, money, percent and abbreviations -> natural Russian words.
    for pattern, replacement in _RU_SPOKEN_REPLACEMENTS:
        value = pattern.sub(replacement, value)
    # Markdown bullets, list markers, dividers and stray brackets.
    value = _RU_NOISE_RE.sub(" ", value)
    # A dash is a pause; a slash separates ideas instead of being voiced.
    value = _RU_DASH_RE.sub(", ", value)
    value = _RU_SLASH_RE.sub(", ", value)
    # Sentence dots are read as a pause, so they become commas: no "точка".
    value = re.sub(r"(?<!\d)\.(?!\d)", ", ", value)
    # Decimal separator is a comma in Russian; thousands dots are removed.
    value = re.sub(r"(?<=\d)\.(?=\d{3}(?!\d))", "", value)
    value = re.sub(r"(?<=\d)\.(?=\d)", ",", value)
    # Tidy punctuation produced above.
    value = re.sub(r"\s+([,;:!?])", r"\1", value)
    value = _RU_DUP_PUNCT_RE.sub(r"\1", value)
    # "слово!, дальше" -> "слово! дальше": no comma right after ! or ?.
    value = re.sub(r"([!?])\s*,\s*", r"\1 ", value)
    value = re.sub(r",\s*,+", ", ", value)
    value = _RU_SPACE_RE.sub(" ", value)
    lines = [_RU_EMPTY_PUNCT_RE.sub("", line).strip() for line in value.splitlines()]
    value = " ".join(line for line in lines if line)
    # No duplicated answers.
    value = _ru_dedupe(value)
    # Final tidy after dedupe: it joins phrases, so no comma may sit after !/?.
    value = re.sub(r"([!?])\s*,\s*", r"\1 ", value)
    value = _RU_TRAILING_PUNCT_RE.sub("", value)
    value = re.sub(r"\s{2,}", " ", value)
    return value.strip(" ,;:")


def _cache_get(key: tuple[str, ...]) -> tuple[bytes, str, str, str] | None:
    data = _cache.get(key)
    if data is not None:
        _cache.move_to_end(key)
    return data


def _cache_put(key: tuple[str, ...], data: bytes, mime: str, provider: str, model: str) -> None:
    _cache[key] = (data, mime, provider, model)
    _cache.move_to_end(key)
    while len(_cache) > _CACHE_LIMIT:
        _cache.popitem(last=False)


def _pack(wav: bytes, speed: float, provider: str, model: str) -> tuple[bytes, str]:
    mp3 = _to_mp3(wav, speed)
    if mp3:
        return mp3, "audio/mpeg"
    return wav, "audio/wav"


def _ru_edge_voice(preset: dict[str, str]) -> str:
    return str(
        preset.get("edge")
        or ("ru-RU-SvetlanaNeural" if preset.get("gender") == "female" else "ru-RU-DmitryNeural")
    )


async def _russian_speech(text: str, preset: dict[str, str]) -> tuple[bytes, str, str]:
    """RU: ElevenLabs clone (if set) → Polza.ai `gpt-4o-mini-tts` → edge-tts.

    When the operator uploaded a reference for this (lang, gender) slot and
    ELEVENLABS_API_KEY is set, the cloned ``eleven_multilingual_v2`` voice speaks
    first so the call really sounds like that speaker. Otherwise Polza is tried
    whenever POLZA_API_KEY is set; any error degrades to the free native Edge
    neural voice `ru-RU-DmitryNeural` / `ru-RU-SvetlanaNeural`, so Russian speech
    never goes silent. The caller has already cleaned the text through
    `normalize_ru_speech`.
    """
    if str(preset.get("elevenlabs_voice_id") or "").strip() and elevenlabs_ready():
        try:
            mp3 = await _elevenlabs_speech(text, preset)
            log.info("ru elevenlabs clone voice=%s chars=%s", elevenlabs_voice_id(preset), len(text))
            return mp3, "audio/mpeg", "elevenlabs"
        except Exception as exc:  # noqa: BLE001 - Polza is the reserve
            log.warning("ru elevenlabs clone failed (%s), trying next engine", type(exc).__name__)
    if polza_tts_ready():
        try:
            mp3 = await _polza_tts_speech(text, preset, "ru")
            return mp3, "audio/mpeg", "polza"
        except Exception as exc:  # noqa: BLE001 - edge-tts is the free reserve
            log.warning(
                "ru polza tts failed (%s), falling back to edge-tts", type(exc).__name__
            )
    else:
        log.info("ru polza tts skipped: POLZA_API_KEY is not set")
    if edge_tts is None:
        raise TtsUnavailable("edge-tts не установлен на сервере")
    edge_voice = _ru_edge_voice(preset)
    edge_rate = str(preset.get("rate") or RU_RATE)
    try:
        mp3 = await _edge_speech_rate(text, edge_voice, edge_rate)
    except Exception as exc:  # noqa: BLE001 - no Russian engine left
        log.warning("ru edge-tts failed (%s), no Russian voice available", type(exc).__name__)
        raise TtsUnavailable("Русский голос временно недоступен") from exc
    log.info("ru edge-tts voice=%s rate=%s chars=%s", edge_voice, edge_rate, len(text))
    return mp3, "audio/mpeg", "edge-tts"


async def _english_speech(text: str, preset: dict[str, str], speed: float) -> tuple[bytes, str, str]:
    """EN: ElevenLabs clone (if set) → Polza.ai → studio voice → Kokoro → edge."""
    if str(preset.get("elevenlabs_voice_id") or "").strip() and elevenlabs_ready():
        try:
            mp3 = await _elevenlabs_speech(text, preset)
            log.info("en elevenlabs clone voice=%s chars=%s", elevenlabs_voice_id(preset), len(text))
            return mp3, "audio/mpeg", "elevenlabs"
        except Exception as exc:  # noqa: BLE001 - Polza is the reserve
            log.warning("en elevenlabs clone failed (%s), trying next engine", type(exc).__name__)
    if polza_tts_ready():
        try:
            mp3 = await _polza_tts_speech(text, preset, "en")
            return mp3, "audio/mpeg", "polza"
        except Exception as exc:  # noqa: BLE001 - next engine is the reserve
            log.warning(
                "en polza tts failed (%s), trying next engine", type(exc).__name__
            )
    else:
        log.info("en polza tts skipped: POLZA_API_KEY is not set")
    voice_id = str(preset.get("id") or "am_michael")
    if elevenlabs_ready():
        try:
            mp3 = await _elevenlabs_speech(text, preset)
            log.info("en elevenlabs voice=%s chars=%s", elevenlabs_voice_id(preset), len(text))
            return mp3, "audio/mpeg", "elevenlabs"
        except Exception as exc:  # noqa: BLE001 - Kokoro is the local reserve
            log.warning("en elevenlabs failed (%s), trying next engine", type(exc).__name__)
    else:
        log.info("en elevenlabs skipped: ELEVENLABS_API_KEY is not set")
    if not _kokoro_gap_check():
        try:
            wav = await asyncio.to_thread(_kokoro_speech_sync, text, voice_id, speed)
            audio, mime = await asyncio.to_thread(_pack, wav, 1.0, "kokoro", voice_id)
            return audio, mime, "kokoro"
        except Exception as exc:  # noqa: BLE001 - degrade to the free network voice
            log.warning("kokoro failed (%s), falling back to edge-tts", type(exc).__name__)
    edge_voice = str(preset.get("edge") or KOKORO_EN_VOICES.get(voice_id, {}).get("edge", EN_VOICE_IDS["male"]))
    try:
        mp3 = await _edge_speech(text, edge_voice, speed)
        return mp3, "audio/mpeg", "edge-tts"
    except Exception as exc:  # noqa: BLE001 - no English engine left
        log.warning("edge-tts failed (%s), no English voice available", type(exc).__name__)
        raise TtsUnavailable("Английский голос временно недоступен") from exc


async def synthesize(
    text: str,
    *,
    voice: str | None = None,
    rate: str | int | float | None = None,
    pitch: str | int | float | None = None,
    lang: str = "ru",
    speed: float | None = None,
    fresh: bool = False,
    style: str | None = None,
    profile: dict | None = None,
    auto_breath: bool = False,
) -> tuple[bytes, dict[str, str]]:
    """Return (audio bytes, meta). Raises TtsUnavailable / TtsInputError."""
    preset = resolve_voice(voice, lang)
    wanted = "en" if str(preset.get("lang") or "ru").startswith("en") else "ru"
    direction: dict[str, object] | None = None
    if style or profile:
        from . import speaker  # noqa: PLC0415 - keep module import graph acyclic

        direction = speaker.style_settings(
            style or str((profile or {}).get("style") or ""),
            wanted,
            profile,
        )
        preset = {
            **preset,
            "instructions": str(direction.get("instructions") or ""),
            "style": str(direction.get("key") or ""),
            "elevenlabs_voice_id": str((profile or {}).get("clone_voice_id") or ""),
        }
    raw_text = clean_text(text)
    if auto_breath:
        from . import speaker  # noqa: PLC0415

        raw_text, _ = speaker.add_breath_pauses(raw_text, wanted)
    base_text = prepare_speech_text(raw_text, wanted) or raw_text
    # Russian always passes the speech normalizer: money/percent/brands become
    # Russian words, emoji and symbols disappear, no accent slip is possible.
    spoken = normalize_ru_speech(base_text) if wanted == "ru" else base_text
    if not spoken.strip(" .,;:!?"):
        raise TtsInputError("Пустой текст для озвучки")
    style_rate = str((direction or {}).get("rate") or "")
    style_pitch = str((direction or {}).get("pitch") or "")
    if wanted == "ru":
        rate_value = _percent(rate or style_rate or None, RU_RATE, -30, 60)
        pitch_value = _hz(pitch or style_pitch or None, "+0Hz")
    else:
        rate_value = _percent(rate or style_rate or None, preset["rate"], -30, 60)
        pitch_value = _hz(pitch or style_pitch or None, preset["pitch"])
    preset = {**preset, "rate": rate_value, "pitch": pitch_value}
    speed_value = max(
        MIN_SPEED,
        min(
            MAX_SPEED,
            float(
                speed
                or (direction or {}).get("speed")
                or (EN_SPEED if wanted == "en" else DEFAULT_SPEED)
            ),
        ),
    )

    # A Polza key, an ElevenLabs key or a keyless edge-only host must never
    # share a cache identity: each engine stores its own rendered phrase.
    if polza_tts_ready():
        engine_tag = POLZA_TTS_ENGINE_TAG
    elif wanted == "ru":
        engine_tag = f"edge-tts:{_ru_edge_voice(preset)}:{rate_value}"
    else:
        engine_tag = ELEVENLABS_ENGINE_TAG if elevenlabs_ready() else "reserve"
    cache_key = (
        "local",
        wanted,
        preset.get("id", ""),
        f"{speed_value:.2f}",
        # A new engine/model must never be served audio from the previous one.
        f"engine:{engine_tag}",
        f"style:{preset.get('style', '')}|rate:{rate_value}|pitch:{pitch_value}",
        spoken,
    )
    cached = None if fresh else _cache_get(cache_key)
    if cached is not None:
        audio, mime, cached_provider, cached_model = cached
        return audio, {
            "voice": preset.get("id", ""),
            "voice_key": preset["key"],
            "rate": rate_value,
            "pitch": pitch_value,
            "speed": f"{speed_value:.2f}",
            "cached": "1",
            "provider": cached_provider,
            "model": cached_model,
            "polza_voice": _polza_voice_for(preset) if cached_provider == "polza" else "",
            "style": str(preset.get("style") or ""),
            "mime": mime,
        }

    if wanted == "en":
        audio, mime, provider = await _english_speech(spoken, preset, speed_value)
        model = (
            POLZA_TTS_MODEL
            if provider == "polza"
            else ELEVENLABS_MODEL if provider == "elevenlabs" else preset.get("id", "")
        )
    else:
        audio, mime, provider = await _russian_speech(spoken, preset)
        model = POLZA_TTS_MODEL if provider == "polza" else _ru_edge_voice(preset)

    if not fresh:
        _cache_put(cache_key, audio, mime, provider, model)
    return audio, {
        "voice": preset.get("id", ""),
        "voice_key": preset["key"],
        "rate": rate_value,
        "pitch": pitch_value,
        "speed": f"{speed_value:.2f}",
        "cached": "0",
        "provider": provider,
        "model": model,
        "polza_voice": _polza_voice_for(preset) if provider == "polza" else "",
        "style": str(preset.get("style") or ""),
        "mime": mime,
    }


def speak_style(rate: str, pitch: str) -> str:
    return f"{rate}/{pitch}"


async def warm_fillers(voices: tuple[str, ...] = ("eugene",)) -> None:
    for key in voices:
        for filler in FILLERS[:2]:
            try:
                await synthesize(filler, voice=key)
            except Exception as exc:  # noqa: BLE001 - warm-up is optional
                log.info("filler warm-up stopped for voice %s (%s)", key, type(exc).__name__)
                break
    log.info("filler warm-up finished (%s cached phrases)", len(_cache))


async def preview_voice(
    voice_key: str, speed: float | None = None, lang: str = "ru", text: str | None = None
) -> tuple[bytes, dict[str, str]]:
    """Always generate a fresh preview; never read or write a disk cache.

    A stale MP3 recorded by an older engine (Adam/Charlotte, ElevenLabs RU, ...)
    must never be replayed, so the old preview cache is fully disabled on both
    sides: no file is read, no file is written, and every request renders a
    brand-new answer. With POLZA_API_KEY set the render is strict Polza.ai
    `openai/gpt-4o-mini-tts` (no fallback); without a key the free edge-tts
    reserve answers. The router additionally sends Cache-Control: no-store.

    `text` is the optional custom phrase typed into the call opener. When it is
    non-empty the clicked voice reads exactly that text; an empty field keeps
    the catalog preview line.
    """
    wanted = "en" if str(lang or "ru").startswith("en") else "ru"
    entry = catalog_entry(voice_key, wanted)
    if entry is None:
        # "custom" / slot ids mean the operator's own speaker: preview it with
        # the slot's engine voice instead of failing with "voice not found".
        slot_voice = speaker_voice_key(voice_key, wanted)
        if slot_voice is not None:
            voice_key = slot_voice
            entry = catalog_entry(voice_key, wanted)
    if entry is None:
        raise TtsInputError("Голос не найден в каталоге")
    key = str(entry.get("key") or voice_key)
    speed_value = max(MIN_SPEED, min(MAX_SPEED, float(speed or DEFAULT_SPEED)))
    fallback_text = (
        "Hi! I'm calling from AI Voice. How is your day going so far?"
        if wanted == "en"
        else "Здравствуйте! Это AI.Voice. Удобно две минуты?"
    )
    custom_text = str(text or "").strip()[:MAX_TEXT]
    text = custom_text or str(entry.get("preview_text") or "").strip() or fallback_text
    # Every preview goes through the same central engine as the live lines:
    # Polza.ai gpt-4o-mini-tts first, edge-tts only on a real failure.
    audio, meta = await synthesize_speech(text, key, wanted, speed_value, fresh=True)
    meta = {**meta, "cached": "0"}
    return audio, meta


def _voice_rows() -> list[dict[str, str]]:
    """RU edge-tts voices + the Kokoro English voices for the picker."""
    rows: list[dict[str, str]] = [
        {
            "key": key,
            "id": voice["id"],
            "label": voice["label"],
            "gender": voice["gender"],
            "lang": "ru",
            "hint": voice["hint"],
            "rate": voice["rate"],
            "pitch": voice["pitch"],
        }
        for key, voice in _RU_VOICE_DEFS.items()
    ]
    rows.extend(
        {
            "key": voice_id,
            "id": voice_id,
            "label": meta["label"],
            "gender": meta["gender"],
            "lang": "en",
            "hint": f"{meta['accent']} · {meta['hint']}",
            "rate": "0%",
            "pitch": "-2Hz",
        }
        for voice_id, meta in KOKORO_EN_VOICES.items()
    )
    return rows


def catalog() -> dict[str, object]:
    library = catalog_voices()
    kokoro_gap = _kokoro_gap_check()
    return {
        "voices": _voice_rows(),
        "library": [
            {
                "key": item.get("key"),
                "title": item.get("title"),
                "description": item.get("description"),
                "gender": item.get("gender"),
                "lang": item.get("lang"),
                "reference_id": item.get("reference_id"),
                "provider": "edge-tts",
                "tags": item.get("tags", []),
                "task_count": item.get("task_count", 0),
                "like_count": item.get("like_count", 0),
                "sample_url": item.get("sample_url", ""),
                "default": item.get("key") == catalog_default(str(item.get("lang") or "ru")),
                # Previews are never cached on disk: every click is a fresh
                # render (native edge-tts for RU) served by /api/voice/preview/{key}.
                "preview": False,
                "preview_url": "",
            }
            for item in library
        ],
        "default": catalog_default("ru"),
        "defaults": {"ru": catalog_default("ru"), "en": catalog_default("en")},
        "speed": DEFAULT_SPEED,
        "speed_en": EN_SPEED,
        "speed_range": [MIN_SPEED, MAX_SPEED],
        "fillers": list(FILLERS),
        "engine": (
            f"polza-{POLZA_TTS_MODEL} (RU/EN)"
            if polza_tts_ready()
            else f"edge-tts-ru (RU) + elevenlabs-{ELEVENLABS_MODEL} (EN)"
        ),
        "primary": "polza" if polza_tts_ready() else "edge-tts",
        "primary_en": (
            "polza"
            if polza_tts_ready()
            else "elevenlabs" if elevenlabs_ready() else "kokoro-onnx"
        ),
        "fallback": (
            "edge-tts ru-RU-DmitryNeural/SvetlanaNeural (RU) / kokoro-onnx + edge-tts en-US (EN)"
        ),
        "polza_tts_ready": polza_tts_ready(),
        "polza_tts_model": POLZA_TTS_MODEL,
        "polza_tts_voices": dict(POLZA_TTS_VOICES_RU),
        "polza_tts_voices_en": dict(POLZA_TTS_VOICES_EN),
        "polza_tts_last_error": polza_tts_last_error(),
        "elevenlabs_model": ELEVENLABS_MODEL,
        "elevenlabs_ready": elevenlabs_ready(),
        "elevenlabs_voices": {
            "male": elevenlabs_voice_id({"gender": "male", "lang": "en"}),
            "female": elevenlabs_voice_id({"gender": "female", "lang": "en"}),
        },
        "elevenlabs_voices_ru": {
            "male": elevenlabs_voice_id({"gender": "male", "lang": "ru"}),
            "female": elevenlabs_voice_id({"gender": "female", "lang": "ru"}),
        },
        "elevenlabs_settings": dict(ELEVENLABS_SETTINGS),
        "elevenlabs_settings_ru": dict(ELEVENLABS_SETTINGS_RU),
        "kokoro_ready": not kokoro_gap,
        "kokoro_note": kokoro_gap,
        "piper_ready": False,
        "piper_note": "Piper is no longer used",
        "ru_rate": RU_RATE,
        "ru_voices": [RU_MALE_VOICE, RU_FEMALE_VOICE],
        # Russian speech is native edge-tts only; the voice clone is retired.
        "fish_clone_ready": False,
        "instructions": TTS_INSTRUCTION,
        "languages": ["ru", "en"],
        "max_text": MAX_TEXT,
        "available": edge_tts is not None,
    }
