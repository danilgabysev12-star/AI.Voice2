"""Configuration for AI.Voice backend.

Secrets are read from d_voice_app/.env (never exposed to the client).
On first run a strong .env is generated automatically so the product can be
started autonomously.
"""
from __future__ import annotations

import os
import secrets
import string
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).resolve().parent.parent
ROOT_DIR = BACKEND_DIR.parent
ENV_FILE = Path(os.getenv("DVOICE_ENV_FILE", str(ROOT_DIR / ".env")))
DATA_DIR = BACKEND_DIR / "data"


def _random_password(length: int = 20) -> str:
    alphabet = string.ascii_letters + string.digits + "!@#$%^&*"
    return "".join(secrets.choice(alphabet) for _ in range(length))


def _bootstrap_env() -> None:
    """Create a local .env with strong secrets on first launch (atomic)."""
    if ENV_FILE.exists():
        return
    content = "\n".join(
        [
            "# AI.Voice — local secrets. NEVER commit or serve this file.",
            "APP_ENV=development",
            f"JWT_SECRET={secrets.token_urlsafe(48)}",
            "SUPERADMIN_PHONE=79241628305",
            f"SUPERADMIN_PASSWORD={_random_password()}",
            "ADMIN_INITIAL_PASSWORD=",
            "ACCESS_TOKEN_TTL=43200",
            "DATABASE_URL=",
            "PHONE_VERIFICATION_PROVIDER=auto",
            "TELEGRAM_GATEWAY=",
            "TELEGRAM_BOT_TOKEN=",
            "TELEGRAM_BOT_USERNAME=",
            "TELEGRAM_WEBHOOK_SECRET=",
            "ADMIN_TELEGRAM_ID=",
            "SMS_RU_API_KEY=",
            "SMS_RU_SENDER=",
            "FLASH_CALL_API_KEY=",
            "FLASH_CALL_API_URL=",
            "FLASH_CALL_SENDER=",
            "DOWNLOAD_WINDOWS_URL=",
            "DOWNLOAD_ANDROID_URL=",
            "POLZA_API_KEY=",
            "POLZA_BASE_URL=https://polza.ai/api/v1",
            "POLZA_MODEL=deepseek/deepseek-v4.1-flash-1017",
            "POLZA_REASONING=minimal",
            "POLZA_TIMEOUT=30",
            "MODEL_POOL_MAX_CONNECTIONS=1500",
            "MODEL_POOL_KEEPALIVE=750",
            "MAX_CONCURRENT_CALLS=1200",
            "TTS_VOICE=ru-RU-DmitryNeural",
            "TTS_RATE=-3%",
            "TTS_PITCH=-2Hz",
            "POLZA_TTS_MODEL=openai/gpt-4o-mini-tts",
            "POLZA_TTS_VOICE_MALE=onyx",
            "POLZA_TTS_VOICE_FEMALE=nova",
            "ELEVENLABS_API_KEY=",
            "ELEVENLABS_MODEL=eleven_multilingual_v2",
            "ELEVENLABS_VOICE_MALE=iP95p4xoKVk53GoZ742B",
            "ELEVENLABS_VOICE_FEMALE=cgSgspJ2msm6clMCkdW9",
            "SBP_PHONE=+7 924 162-83-05",
            "TRIAL_MAX_SECONDS=180",
            "TRIAL_MAX_TURNS=6",
            "TRIAL_MAX_PER_IP=3",
            "ALLOWED_ORIGINS=",
            "ALLOWED_HOSTS=",
            "TRUST_PROXY=false",
            "DATA_DIR=backend/data",
            "",
        ]
    )
    try:
        fd = os.open(ENV_FILE, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
        try:
            os.chmod(ENV_FILE, 0o600)
        except OSError:
            pass
    except FileExistsError:
        pass


_bootstrap_env()
load_dotenv(ENV_FILE, override=False)


def normalize_asyncpg_dsn(raw: str) -> str:
    """Turn any Postgres URL into the plain form asyncpg accepts."""
    value = (raw or "").strip()
    if not value:
        return ""
    value = value.replace("postgresql+asyncpg://", "postgresql://", 1)
    value = value.replace("postgres+asyncpg://", "postgres://", 1)
    if value.startswith("postgres://"):
        value = "postgresql://" + value[len("postgres://"):]
    return value


def normalize_sqlalchemy_dsn(raw: str) -> str:
    """Canonical async SQLAlchemy URL: postgresql+asyncpg://user:pass@host/db."""
    value = normalize_asyncpg_dsn(raw)
    if not value:
        return ""
    return "postgresql+asyncpg://" + value[len("postgresql://"):]


def _as_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _as_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default


def normalize_phone(raw: str) -> str:
    """Normalize a Russian phone number to 11 digits starting with 7."""
    digits = "".join(ch for ch in (raw or "") if ch.isdigit())
    if len(digits) == 10:
        digits = "7" + digits
    if len(digits) == 11 and digits[0] == "8":
        digits = "7" + digits[1:]
    if len(digits) != 11 or not digits.startswith("7"):
        raise ValueError("Укажите корректный номер телефона в формате +7XXXXXXXXXX")
    return digits


def mask_phone(phone: str) -> str:
    if len(phone) < 6:
        return "***"
    return f"+{phone[0]} ({phone[1:4]}) ***-{phone[-2:]}"


@dataclass(frozen=True)
class Settings:
    app_name: str = "AI.Voice API"
    version: str = "3.0.0"
    brand_name: str = "AI.Voice"
    brand_tagline: str = "Интеллектуальная платформа многопоточных ИИ-продаж"
    env: str = field(default_factory=lambda: os.getenv("APP_ENV", "development").strip().lower())
    jwt_secret: str = field(default_factory=lambda: os.getenv("JWT_SECRET", "").strip())
    jwt_issuer: str = "dvoice-api"
    jwt_audience: str = "dvoice-client"
    access_token_ttl: int = field(default_factory=lambda: _as_int("ACCESS_TOKEN_TTL", 43200))
    superadmin_phone: str = field(
        default_factory=lambda: normalize_phone(os.getenv("SUPERADMIN_PHONE", "79241628305"))
    )
    superadmin_password: str = field(
        default_factory=lambda: os.getenv("SUPERADMIN_PASSWORD", "").strip()
    )
    admin_initial_password: str = field(
        default_factory=lambda: os.getenv("ADMIN_INITIAL_PASSWORD", "").strip()
    )
    database_url: str = field(
        default_factory=lambda: os.getenv("DATABASE_URL", "").strip()
    )
    phone_verification_provider: str = field(
        default_factory=lambda: os.getenv("PHONE_VERIFICATION_PROVIDER", "auto").strip().lower()
    )
    telegram_gateway: str = field(
        default_factory=lambda: os.getenv("TELEGRAM_GATEWAY", "").strip()
    )
    telegram_bot_token: str = field(
        default_factory=lambda: (
            os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
            or (os.getenv("TELEGRAM_GATEWAY", "").strip() if ":" in os.getenv("TELEGRAM_GATEWAY", "") else "")
        )
    )
    telegram_bot_username: str = field(
        default_factory=lambda: os.getenv("TELEGRAM_BOT_USERNAME", "").strip().lstrip("@")
    )
    telegram_webhook_secret: str = field(
        default_factory=lambda: os.getenv("TELEGRAM_WEBHOOK_SECRET", "").strip()
    )
    admin_telegram_id: str = field(
        default_factory=lambda: os.getenv("ADMIN_TELEGRAM_ID", "").strip()
    )
    sms_ru_api_key: str = field(
        default_factory=lambda: os.getenv("SMS_RU_API_KEY", "").strip()
    )
    sms_ru_sender: str = field(
        default_factory=lambda: os.getenv("SMS_RU_SENDER", "").strip()
    )
    flash_call_api_key: str = field(
        default_factory=lambda: os.getenv("FLASH_CALL_API_KEY", "").strip()
    )
    flash_call_api_url: str = field(
        default_factory=lambda: os.getenv("FLASH_CALL_API_URL", "").strip()
    )
    flash_call_sender: str = field(
        default_factory=lambda: os.getenv("FLASH_CALL_SENDER", "AI.Voice").strip()
    )
    download_windows_url: str = field(
        default_factory=lambda: os.getenv("DOWNLOAD_WINDOWS_URL", "").strip()
    )
    download_android_url: str = field(
        default_factory=lambda: os.getenv("DOWNLOAD_ANDROID_URL", "").strip()
    )
    # GitHub Release that holds the signed AI.Voice builds. The API proxies these
    # assets so the browser always downloads from our own HTTPS domain.
    release_repo: str = field(
        default_factory=lambda: os.getenv(
            "RELEASE_REPO", "danilgabysev12-star/AI.Voice2"
        ).strip()
    )
    release_tag: str = field(
        default_factory=lambda: os.getenv("RELEASE_TAG", "latest").strip() or "latest"
    )
    polza_api_key: str = field(default_factory=lambda: os.getenv("POLZA_API_KEY", "").strip())
    polza_base_url: str = field(
        default_factory=lambda: os.getenv("POLZA_BASE_URL", "https://polza.ai/api/v1").rstrip("/")
    )
    polza_model: str = field(
        default_factory=lambda: os.getenv(
            "POLZA_MODEL", "deepseek/deepseek-v4.1-flash-1017"
        ).strip()
    )
    polza_reasoning: str = field(
        default_factory=lambda: os.getenv("POLZA_REASONING", "minimal").strip()
    )
    polza_timeout: int = field(default_factory=lambda: _as_int("POLZA_TIMEOUT", 30))
    model_pool_max_connections: int = field(
        default_factory=lambda: _as_int("MODEL_POOL_MAX_CONNECTIONS", 1500)
    )
    model_pool_keepalive: int = field(
        default_factory=lambda: _as_int("MODEL_POOL_KEEPALIVE", 750)
    )
    max_concurrent_calls: int = field(default_factory=lambda: _as_int("MAX_CONCURRENT_CALLS", 1200))
    tts_voice: str = field(
        default_factory=lambda: os.getenv("TTS_VOICE", "ru-RU-DmitryNeural").strip()
    )
    tts_rate: str = field(default_factory=lambda: os.getenv("TTS_RATE", "-3%").strip())
    tts_pitch: str = field(default_factory=lambda: os.getenv("TTS_PITCH", "-2Hz").strip())
    polza_tts_model: str = field(
        default_factory=lambda: os.getenv("POLZA_TTS_MODEL", "openai/gpt-4o-mini-tts").strip()
    )
    polza_tts_voice_male: str = field(
        default_factory=lambda: os.getenv("POLZA_TTS_VOICE_MALE", "onyx").strip()
    )
    polza_tts_voice_female: str = field(
        default_factory=lambda: os.getenv("POLZA_TTS_VOICE_FEMALE", "coral").strip()
    )
    elevenlabs_api_key: str = field(
        default_factory=lambda: os.getenv("ELEVENLABS_API_KEY", "").strip()
    )
    elevenlabs_model: str = field(
        default_factory=lambda: os.getenv("ELEVENLABS_MODEL", "eleven_multilingual_v2").strip()
    )
    elevenlabs_voice_male: str = field(
        default_factory=lambda: os.getenv(
            "ELEVENLABS_VOICE_MALE", "iP95p4xoKVk53GoZ742B"
        ).strip()
    )
    elevenlabs_voice_female: str = field(
        default_factory=lambda: os.getenv(
            "ELEVENLABS_VOICE_FEMALE", "cgSgspJ2msm6clMCkdW9"
        ).strip()
    )
    # Optional cloned voice: one exact Voice ID overrides both presets.
    elevenlabs_voice_id: str = field(
        default_factory=lambda: os.getenv("ELEVENLABS_VOICE_ID", "").strip()
    )
    # Fish Audio voice cloning (optional): key + reference model id.
    fish_audio_api_key: str = field(
        default_factory=lambda: (
            os.getenv("FISH_AUDIO_API_KEY", "").strip() or os.getenv("FISH_API_KEY", "").strip()
        )
    )
    fish_audio_reference_id: str = field(
        default_factory=lambda: os.getenv("FISH_AUDIO_REFERENCE_ID", "").strip()
    )
    fish_audio_model: str = field(
        default_factory=lambda: os.getenv("FISH_AUDIO_MODEL", "speech-1.6").strip()
    )
    fish_audio_base_url: str = field(
        default_factory=lambda: os.getenv("FISH_AUDIO_BASE_URL", "https://api.fish.audio").rstrip("/")
    )
    polza_tts_timeout: int = field(default_factory=lambda: _as_int("POLZA_TTS_TIMEOUT", 35))
    voice_reference_dir: Path = field(default_factory=lambda: DATA_DIR / "voice_reference")
    sbp_phone: str = field(
        default_factory=lambda: os.getenv("SBP_PHONE", "+7 924 162-83-05").strip()
    )
    allowed_origins: tuple[str, ...] = field(
        default_factory=lambda: tuple(
            origin.strip()
            for origin in os.getenv("ALLOWED_ORIGINS", "").split(",")
            if origin.strip()
        )
    )
    allowed_hosts: tuple[str, ...] = field(
        default_factory=lambda: tuple(
            host.strip()
            for host in os.getenv("ALLOWED_HOSTS", "").split(",")
            if host.strip()
        )
    )
    trust_proxy: bool = field(default_factory=lambda: _as_bool("TRUST_PROXY", False))
    db_path: Path = field(
        default_factory=lambda: (
            Path(os.getenv("DVOICE_DB_PATH", "")).resolve()
            if os.getenv("DVOICE_DB_PATH")
            else DATA_DIR / "dvoice.sqlite3"
        )
    )
    client_dir: Path = field(default_factory=lambda: ROOT_DIR / "client" / "web")
    sip_config_path: Path = field(default_factory=lambda: BACKEND_DIR / "sip_config.json")
    trial_max_seconds: int = field(default_factory=lambda: _as_int("TRIAL_MAX_SECONDS", 180))
    trial_max_turns: int = field(default_factory=lambda: _as_int("TRIAL_MAX_TURNS", 6))
    trial_max_per_ip: int = field(default_factory=lambda: _as_int("TRIAL_MAX_PER_IP", 3))
    max_body_bytes: int = field(default_factory=lambda: _as_int("MAX_BODY_BYTES", 1_048_576))
    admin_password_file: Path = field(
        default_factory=lambda: Path(
            os.getenv("ADMIN_PASSWORD_FILE", str(ROOT_DIR / "current_admin_pass.txt"))
        ).resolve()
    )
    password_rotate_check_sec: int = field(
        default_factory=lambda: _as_int("PASSWORD_ROTATE_CHECK_SEC", 60)
    )
    password_rotation_enabled: bool = field(
        default_factory=lambda: _as_bool("PASSWORD_ROTATION_ENABLED", False)
    )

    @property
    def is_production(self) -> bool:
        return self.env == "production"

    @property
    def root_dir(self) -> Path:
        return ROOT_DIR

    @property
    def is_postgres(self) -> bool:
        return self.database_url.lower().startswith(
            ("postgres://", "postgresql://", "postgresql+asyncpg://")
        )

    @property
    def database_dsn(self) -> str:
        """DSN for asyncpg: plain postgresql:// (asyncpg rejects +asyncpg)."""
        return normalize_asyncpg_dsn(self.database_url)

    @property
    def database_url_async(self) -> str:
        """Canonical SQLAlchemy-style DSN: postgresql+asyncpg://..."""
        return normalize_sqlalchemy_dsn(self.database_url)

    @property
    def cors_origins(self) -> list[str]:
        """Explicit allow-list. Native shells are added by default."""
        base = [
            "http://localhost:8000",
            "http://127.0.0.1:8000",
            "http://localhost:8010",
            "http://127.0.0.1:8010",
            "tauri://localhost",
            "http://tauri.localhost",
            "https://tauri.localhost",
            "capacitor://localhost",
            "https://localhost",
        ]
        out: list[str] = []
        for origin in [*base, *self.allowed_origins]:
            if origin and origin not in out:
                out.append(origin)
        return out

    def __post_init__(self) -> None:
        if len(self.jwt_secret) < 32:
            raise RuntimeError(
                "JWT_SECRET missing or too short (min 32 chars). "
                "Delete or fix d_voice_app/.env and restart."
            )
        if self.jwt_secret.lower() in {"changeme", "secret", "dev", "test"}:
            raise RuntimeError("JWT_SECRET is a known weak value; regenerate it.")


settings = Settings()
ENV_FILE.parent.mkdir(parents=True, exist_ok=True)
DATA_DIR.mkdir(parents=True, exist_ok=True)
if not settings.is_postgres:
    settings.db_path.parent.mkdir(parents=True, exist_ok=True)
