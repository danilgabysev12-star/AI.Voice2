"""Speech output: ElevenLabs studio voice first, edge-tts / Kokoro reserve.

Primary: ElevenLabs `eleven_multilingual_v2` via
POST https://api.elevenlabs.io/v1/text-to-speech/{voice_id} with the
`xi-api-key` header. Both languages use the same live-human pair — Adam
(pNInz6obpgDQGcFmaJgB, deep velvet podcast-host baritone) / Charlotte
(XB0fDUnXU5powFXDhCwa, bright expressive trainer female) — with one shared
profile: stability 0.25 / similarity_boost 0.86 / style 0.60 / speaker boost
on. Low stability plus high style removes the flat "smooth robot" monotone.
All four IDs are overridable through ELEVENLABS_VOICE_MALE /
ELEVENLABS_VOICE_FEMALE / ELEVENLABS_VOICE_RU_MALE /
ELEVENLABS_VOICE_RU_FEMALE. Enabled purely by ELEVENLABS_API_KEY.
Before synthesis `prepare_speech_text` strips markdown/symbol noise, keeps
English words in Latin script for a clean English accent inside Russian
speech, and never lets a period be voiced.

Reserve (no key, or the API answered with an error): clean `edge-tts` neural
voices `ru-RU-DmitryNeural` (Евгений) and `ru-RU-SvetlanaNeural` (Ксения) for
Russian at a smooth +10% rate — no pitch shift, no SSML, no phonetic rewrites.
If `FISH_API_KEY` is set and `d_voice_app/my_voice.mp3` exists, the same phrase
is cloned through https://api.fish.audio/v1/tts instead.
English: local `kokoro-onnx` (am_michael / af_heart); edge-tts en-US backup.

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
# Russian delivery: plain edge-tts neural voice, smooth +10% pace, no pitch.
RU_RATE = "+10%"
RU_SAMPLE_RATE = 24000
EN_SPEED = 1.08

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
# English default pair: Adam (deep, confident, velvet podcast-host baritone)
# and Charlotte (bright, lively, clearly articulated media-trainer female).
ELEVENLABS_VOICES_EN: dict[str, str] = {
    "male": (os.getenv("ELEVENLABS_VOICE_MALE", "").strip()
             or settings.elevenlabs_voice_male.strip()
             or "pNInz6obpgDQGcFmaJgB"),  # Adam
    "female": (os.getenv("ELEVENLABS_VOICE_FEMALE", "").strip()
               or settings.elevenlabs_voice_female.strip()
               or "XB0fDUnXU5powFXDhCwa"),  # Charlotte
}
# Russian uses the same two archetypes, overridable per Render Environment
# variable: Adam for the deep host timbre, Charlotte for the live trainer
# delivery. Both stay articulate in eleven_multilingual_v2 Russian.
ELEVENLABS_VOICES_RU: dict[str, str] = {
    "male": (os.getenv("ELEVENLABS_VOICE_RU_MALE", "").strip()
             or "pNInz6obpgDQGcFmaJgB"),  # Adam
    "female": (os.getenv("ELEVENLABS_VOICE_RU_FEMALE", "").strip()
               or "XB0fDUnXU5powFXDhCwa"),  # Charlotte
}
# Backwards-compatible alias: the English pair used to be the global default.
ELEVENLABS_VOICES: dict[str, str] = ELEVENLABS_VOICES_EN
# One exact cloned Voice ID (ELEVENLABS_VOICE_ID) overrides both presets.
ELEVENLABS_VOICE_OVERRIDE = (
    os.getenv("ELEVENLABS_VOICE_ID", "").strip() or settings.elevenlabs_voice_id.strip()
)
# One live-human profile for both languages. Low stability releases natural
# pitch movement, a high style value adds real emotional colour, and speaker
# boost keeps the voice present — no "smooth robot" delivery. Each value can
# be tuned from the Render dashboard without a redeploy of the code.
def _env_float(name: str, default: float, low: float = 0.0, high: float = 1.0) -> float:
    try:
        value = float((os.getenv(name, "") or "").strip() or default)
    except (TypeError, ValueError):
        value = default
    return max(low, min(high, value))


ELEVENLABS_SETTINGS: dict[str, object] = {
    "stability": _env_float("ELEVENLABS_STABILITY", 0.25),
    "similarity_boost": _env_float("ELEVENLABS_SIMILARITY_BOOST", 0.86),
    "style": _env_float("ELEVENLABS_STYLE", 0.60),
    "use_speaker_boost": True,
}
# Russian shares the exact same live profile.
ELEVENLABS_SETTINGS_RU: dict[str, object] = dict(ELEVENLABS_SETTINGS)
# Bumped whenever the engine or its settings change: stale preview MP3s that
# were produced by the old edge-tts fallback are regenerated instead of served.
ELEVENLABS_ENGINE_TAG = (
    f"{ELEVENLABS_MODEL}-{'1' if ELEVENLABS_VOICE_OVERRIDE else '0'}"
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
    if ELEVENLABS_VOICE_OVERRIDE:
        return ELEVENLABS_VOICE_OVERRIDE
    gender = "female" if str((preset or {}).get("gender") or "male") == "female" else "male"
    pool = ELEVENLABS_VOICES_EN if _elevenlabs_lang(preset) == "en" else ELEVENLABS_VOICES_RU
    return pool[gender]


def elevenlabs_voice_settings(preset: dict[str, str] | None = None) -> dict[str, object]:
    """Both languages share the live-human delivery profile."""
    source = ELEVENLABS_SETTINGS_RU if _elevenlabs_lang(preset) == "ru" else ELEVENLABS_SETTINGS
    return dict(source)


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
        "edge": "en-US-AvaMultilingualNeural",
        "hint": "тёплый живой американский женский",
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
    "Голос: ElevenLabs eleven_multilingual_v2 при заданном "
    "ELEVENLABS_API_KEY (ru/en: Adam / Charlotte, stability 0.25, style 0.60), "
    "иначе edge-tts ru-RU-DmitryNeural / ru-RU-SvetlanaNeural, темп +10%."
)
TTS_INSTRUCTION_EN = "Local CPU voice (Kokoro / edge-tts)."

_RU_VOICE_DEFS: dict[str, dict[str, str]] = {
    "eugene": {
        "id": "eugene",
        "edge": "ru-RU-DmitryNeural",
        "label": "Евгений",
        "gender": "male",
        "lang": "ru",
        "hint": "Мужской, уверенный — холодные звонки и продажи",
        "rate": RU_RATE,
        "pitch": "+0Hz",
    },
    "xenia": {
        "id": "xenia",
        "edge": "ru-RU-SvetlanaNeural",
        "label": "Ксения",
        "gender": "female",
        "lang": "ru",
        "hint": "Женский, мягкий — входящие звонки и сервис",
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
_CACHE_LIMIT = 128
_cache: OrderedDict[tuple[str, ...], tuple[bytes, str, str, str]] = OrderedDict()

# edge-tts is only an optional English fallback; serialise and space requests.
ATTEMPT_TIMEOUT = 12.0
MIN_INTERVAL = 1.0
_synth_lock: asyncio.Lock | None = None
_last_request_at = 0.0

VOICE_CATALOG_PATH = Path(__file__).resolve().parents[2] / "voices_catalog.json"
PREVIEW_DIR = settings.root_dir / "client" / "audio_previews"
DEFAULT_SPEED = 1.12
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


def _to_mp3(wav: bytes, speed: float = 1.0) -> bytes:
    """Transcode WAV -> MP3 (and apply speed via atempo in the same pass)."""
    exe = _ffmpeg_exe()
    if not exe:
        return b""
    filters: list[str] = []
    if abs(float(speed or 1.0) - 1.0) > 0.02:
        filters.append(f"atempo={max(0.5, min(2.0, float(speed))):.3f}")
    command = [exe, "-hide_banner", "-loglevel", "error", "-f", "wav", "-i", "pipe:0"]
    if filters:
        command += ["-filter:a", ",".join(filters)]
    command += ["-ac", "1", "-ar", "48000", "-b:a", "128k", "-f", "mp3", "pipe:1"]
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
def resolve_voice(raw: str | None, lang: str = "ru") -> dict[str, str]:
    value = (raw or "").strip()
    wanted = "en" if (lang or "ru").lower().startswith("en") else "ru"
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


async def synthesize_speech(text: str, **kwargs) -> tuple[bytes, dict[str, str]]:
    """Single entrypoint for every call line and the voice test button.

    The phrase is handed over untouched: no phonetic rewrites, no syllable or
    sentence slicing, no SSML and no `+` stripping.
    """
    return await synthesize(text, **kwargs)


_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def clean_text(raw: str) -> str:
    """Strip control characters only; the spoken phrase stays whole."""
    text = _CONTROL_RE.sub("", str(raw or "")).strip()
    if not text:
        raise TtsInputError("Пустой текст для озвучки")
    return text


# Characters that must never reach the synthesizer: markdown bullets, list
# markers, dividers and typographic dashes are silently dropped (they would
# otherwise be spelled out or turned into an odd pause).
_SPEAK_DROP_RE = re.compile(r"[\*#_\\|•·—–]")
# Latin abbreviations joined by a dot (AI.Voice, AI. Voice, B2B.Platform) are
# split by a space so eleven_multilingual_v2 reads them with a clean English
# accent instead of letter-by-letter.
_ABBREV_DOT_RE = re.compile(r"(?<=[A-Z0-9])\.(?=\s*[A-Z])")
# Sentence-final dots become commas: a dot would be swallowed anyway, a comma
# keeps the same natural pause without ever voicing a "точка".
_SENTENCE_DOT_RE = re.compile(r"(?<!\d)\.(?!\d)")
_SLASH_RE = re.compile(r"\s*/\s*")
_SPACES_RE = re.compile(r"[ \t]{2,}")
_COMMA_RUN_RE = re.compile(r"\s*[,;:]\s*(?=[,;:])")
_SPACE_BEFORE_PUNCT_RE = re.compile(r"\s+([,;:!?])")
_EMPTY_PUNCT_RE = re.compile(r"^[\s,;:]+")


def prepare_speech_text(raw: str, lang: str = "ru") -> str:
    """Turn arbitrary UI text into clean spoken text for both languages.

    English words stay in Latin script, so `eleven_multilingual_v2` pronounces
    them with a natural English accent instead of a Russian letter-by-letter
    reading. Dots, bullets, dashes, underscores, slashes and other symbols are
    never voiced: an ellipsis becomes a natural comma pause, `AI.Voice` becomes
    `AI Voice`, trailing dots/colons of headings disappear, and in Russian
    `₽` / `%` / `2ГИС` are spoken as `рублей` / `процентов` / `два гис`.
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
    )
    # Ellipsis (and repeated dots) is a pause, not three "точки".
    text = re.sub(r"\.{2,}", ", ", text).replace("…", ", ")
    # Currency / percent / brand names are spoken as words (RU delivery).
    if russian:
        text = re.sub(r"\s*₽", " рублей", text)
        text = re.sub(r"(\d)\s*%", r"\1 процентов", text)
        text = re.sub(r"\s*%", " процентов", text)
        text = re.sub(r"(?i)2\s*гис", "два гис", text)
        text = text.replace("№", " номер ")
        text = re.sub(r"(?i)\bт\.\s*д\.", "так далее", text)
    else:
        text = re.sub(r"\s*%", " percent", text)
        text = re.sub(r"\s*₽", " rubles", text)
    # AI.Voice -> AI Voice (Latin-only dotted abbreviations).
    text = _ABBREV_DOT_RE.sub(" ", text)
    # A lowercase word followed by a Latin word ends a sentence: comma pause.
    text = re.sub(r"(?<=[a-z])\.(?=\s*[A-Za-z])", ", ", text)
    # Markdown / bullet / divider symbols are never spoken.
    text = _SPEAK_DROP_RE.sub(" ", text)
    text = _SLASH_RE.sub(", ", text)
    # Remaining sentence dots become commas so no period is ever voiced.
    text = _SENTENCE_DOT_RE.sub(", ", text)
    # Headings often end with "Title:" or "Title." — drop the dangling mark.
    text = re.sub(r"(?m)[ \t]*[:.]+[ \t]*$", "", text)
    # Tidy the punctuation we just produced.
    text = _SPACE_BEFORE_PUNCT_RE.sub(r"\1", text)
    text = _COMMA_RUN_RE.sub("", text)
    text = re.sub(r",\s*,+", ", ", text)
    text = re.sub(r"([!?])[,\s]*\1+", r"\1", text)
    text = _SPACES_RE.sub(" ", text)
    lines = [_EMPTY_PUNCT_RE.sub("", line).strip() for line in text.splitlines()]
    text = " ".join(line for line in lines if line)
    text = re.sub(r"\s+([,;:!?])", r"\1", text)
    return text.strip(" ,;:")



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
    """RU: ElevenLabs studio voice → (optional Fish clone) → clean edge-tts.

    Without ELEVENLABS_API_KEY the very first attempt is skipped, so a cloud
    deployment with no key boots straight onto edge-tts (+10%, no pitch).
    """
    edge_voice = _ru_edge_voice(preset)
    if elevenlabs_ready():
        try:
            mp3 = await _elevenlabs_speech(text, preset)
            log.info("ru elevenlabs voice=%s chars=%s", elevenlabs_voice_id(preset), len(text))
            return mp3, "audio/mpeg", "elevenlabs"
        except Exception as exc:  # noqa: BLE001 - keep the local/network reserves alive
            log.warning("ru elevenlabs failed (%s), trying next engine", type(exc).__name__)
    else:
        log.info("ru elevenlabs skipped: ELEVENLABS_API_KEY is not set")
    if os.getenv("FISH_API_KEY", "").strip() and MY_VOICE_PATH.is_file():
        try:
            mp3 = await _fish_speech(text)
            log.info("ru fish clone voice chars=%s", len(text))
            return mp3, "audio/mpeg", "fish-audio"
        except Exception as exc:  # noqa: BLE001 - edge-tts stays the reserve
            log.warning("ru fish failed (%s), using edge-tts", type(exc).__name__)
    try:
        mp3 = await _edge_speech_rate(text, edge_voice, RU_RATE)
        return mp3, "audio/mpeg", "edge-tts"
    except Exception as exc:  # noqa: BLE001 - no Russian engine left
        log.warning("ru edge-tts failed (%s), no Russian voice available", type(exc).__name__)
        raise TtsUnavailable("Русский голос временно недоступен") from exc


async def _english_speech(text: str, preset: dict[str, str], speed: float) -> tuple[bytes, str, str]:
    """EN: ElevenLabs studio voice → local Kokoro-ONNX → free edge-tts."""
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
) -> tuple[bytes, dict[str, str]]:
    """Return (audio bytes, meta). Raises TtsUnavailable / TtsInputError."""
    preset = resolve_voice(voice, lang)
    wanted = "en" if str(preset.get("lang") or "ru").startswith("en") else "ru"
    spoken = prepare_speech_text(clean_text(text), wanted) or clean_text(text)
    if not spoken.strip(" .,;:!?"):
        raise TtsInputError("Пустой текст для озвучки")
    if wanted == "ru":
        rate_value = RU_RATE
        pitch_value = "+0Hz"
    else:
        rate_value = _percent(rate, preset["rate"], -30, 60)
        pitch_value = _hz(pitch, preset["pitch"])
    speed_value = max(
        MIN_SPEED,
        min(MAX_SPEED, float(speed or (EN_SPEED if wanted == "en" else DEFAULT_SPEED))),
    )

    cache_key = (
        "local",
        wanted,
        preset.get("id", ""),
        f"{speed_value:.2f}",
        # A new engine/model must never be served audio from the previous one.
        f"engine:{ELEVENLABS_ENGINE_TAG if elevenlabs_ready() else 'reserve'}",
        spoken,
    )
    cached = _cache_get(cache_key)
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
            "mime": mime,
        }

    if wanted == "en":
        audio, mime, provider = await _english_speech(spoken, preset, speed_value)
        model = ELEVENLABS_MODEL if provider == "elevenlabs" else preset.get("id", "")
    else:
        audio, mime, provider = await _russian_speech(spoken, preset)
        model = (
            ELEVENLABS_MODEL if provider == "elevenlabs"
            else _ru_edge_voice(preset) if provider == "edge-tts"
            else provider
        )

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


def _preview_meta_path(target: Path) -> Path:
    """Sidecar JSON that records which engine produced a cached preview MP3."""
    return target.with_suffix(target.suffix + ".json")


def _preview_cache_meta(target: Path) -> dict[str, str] | None:
    """Cached preview metadata, or None when the file must be regenerated.

    Old previews recorded by the edge-tts fallback are rejected as soon as an
    ELEVENLABS_API_KEY is present (or the ElevenLabs model changed), so the
    library never plays a stale non-studio recording.
    """
    try:
        if not target.is_file() or target.stat().st_size <= 1024:
            return None
    except OSError:
        return None
    meta: dict[str, str] = {}
    try:
        raw = json.loads(_preview_meta_path(target).read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            meta = {str(k): str(v) for k, v in raw.items()}
    except (OSError, ValueError):
        meta = {}
    provider = meta.get("provider", "")
    model = meta.get("model", "")
    if elevenlabs_ready():
        if provider != "elevenlabs" or model != ELEVENLABS_MODEL:
            log.info(
                "preview cache rejected (%s, provider=%s model=%s) — regenerating with ElevenLabs",
                target.name,
                provider or "unknown",
                model or "unknown",
            )
            return None
    elif not provider:
        provider = "edge-tts"
        model = model or "edge-tts"
    return {"provider": provider, "model": model}


async def preview_voice(
    voice_key: str, speed: float | None = None, lang: str = "ru"
) -> tuple[bytes, dict[str, str]]:
    """Return a cached MP3 preview for a catalog voice (generate once)."""
    wanted = "en" if str(lang or "ru").startswith("en") else "ru"
    entry = catalog_entry(voice_key, wanted)
    if entry is None:
        raise TtsInputError("Голос не найден в каталоге")
    key = str(entry.get("key") or voice_key)
    speed_value = max(MIN_SPEED, min(MAX_SPEED, float(speed or DEFAULT_SPEED)))
    target = preview_path(key, speed_value, wanted)
    cached_meta = _preview_cache_meta(target)
    if cached_meta is not None:
        data = target.read_bytes()
        if len(data) > 1024:
            return data, {
                "voice": key,
                "voice_key": key,
                "rate": "0%",
                "pitch": "-2Hz",
                "speed": f"{speed_value:.2f}",
                "cached": "1",
                "provider": cached_meta.get("provider", "cache"),
                "model": cached_meta.get("model", "preview"),
                "mime": "audio/mpeg",
            }
    fallback_text = (
        "Hi! I'm calling from AI Voice. How is your day going so far?"
        if wanted == "en"
        else "Здравствуйте! Это AI.Voice. Удобно две минуты?"
    )
    text = str(entry.get("preview_text") or "").strip() or fallback_text
    audio, meta = await synthesize_speech(text, voice=key, lang=wanted, speed=speed_value)
    if meta.get("mime") == "audio/mpeg":
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(audio)
            _preview_meta_path(target).write_text(
                json.dumps(
                    {
                        "provider": meta.get("provider", ""),
                        "model": meta.get("model", ""),
                        "engine": ELEVENLABS_ENGINE_TAG,
                        "voice_key": key,
                        "lang": wanted,
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
        except OSError as exc:
            log.warning("preview cache write failed: %s", type(exc).__name__)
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
    fish_ready = bool(os.getenv("FISH_API_KEY", "").strip()) and MY_VOICE_PATH.is_file()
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
                "preview": preview_path(str(item.get("key")), DEFAULT_SPEED).is_file(),
                "preview_url": f"/audio_previews/{preview_path(str(item.get('key')), DEFAULT_SPEED).name}",
            }
            for item in library
        ],
        "default": catalog_default("ru"),
        "defaults": {"ru": catalog_default("ru"), "en": catalog_default("en")},
        "speed": DEFAULT_SPEED,
        "speed_en": EN_SPEED,
        "speed_range": [MIN_SPEED, MAX_SPEED],
        "fillers": list(FILLERS),
        "engine": f"elevenlabs-{ELEVENLABS_MODEL} + kokoro-onnx-en",
        "primary": "elevenlabs" if elevenlabs_ready() else "edge-tts",
        "fallback": "fish-audio/edge-tts ru-RU (RU) / kokoro-onnx + edge-tts en-US (EN)",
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
        "ru_voices": ["ru-RU-DmitryNeural", "ru-RU-SvetlanaNeural"],
        "fish_clone_ready": fish_ready,
        "instructions": TTS_INSTRUCTION,
        "languages": ["ru", "en"],
        "max_text": MAX_TEXT,
        "available": edge_tts is not None,
    }
