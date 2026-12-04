"""Security primitives: password hashing, JWT, input sanitizing, redaction."""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
from passlib.context import CryptContext

from .config import settings

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto", bcrypt__rounds=12)
# Precomputed once: verifying a dummy hash keeps timing close for unknown users
# without paying for a fresh bcrypt hash on every failed login.
_DUMMY_HASH = pwd_context.hash("dvoice-dummy-password-1")

BCRYPT_MAX_BYTES = 72
_DEVICE_RE = re.compile(r"^[A-Za-z0-9_-]{16,128}$")
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_SECRETISH_RE = re.compile(
    r"(?i)\b(sk-[a-z0-9_-]{8,}|eyJ[a-z0-9_-]{10,}\.[a-z0-9_-]{10,}\.[a-z0-9_-]{10,})\b"
)


class AuthError(Exception):
    """Raised when a token is missing, expired or revoked."""


def validate_new_password(password: str, min_length: int = 6) -> str:
    """Length-only policy for password changes / env-provided admin password."""
    if not isinstance(password, str) or not (min_length <= len(password) <= 72):
        raise ValueError(f"Пароль должен содержать от {min_length} до 72 символов")
    if len(password.encode("utf-8")) > BCRYPT_MAX_BYTES:
        raise ValueError("Пароль слишком длинный: максимум 72 байта")
    if password.lower() in {"123456", "qwerty", "password", "admin1"}:
        raise ValueError("Пароль слишком простой")
    return password


def validate_password(password: str) -> str:
    validate_new_password(password, 8)
    if not re.search(r"[A-Za-zА-Яа-я]", password) or not re.search(r"\d", password):
        raise ValueError("Пароль должен содержать буквы и хотя бы одну цифру")
    return password


def hash_password(password: str, min_length: int = 8) -> str:
    if min_length >= 8:
        validate_password(password)
    else:
        validate_new_password(password, min_length)
    return pwd_context.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    if not password or len(password.encode("utf-8")) > BCRYPT_MAX_BYTES:
        return False
    try:
        return pwd_context.verify(password, password_hash)
    except (ValueError, TypeError):
        return False


def dummy_verify() -> None:
    """Constant work on unknown phone to reduce user-enumeration timing."""
    pwd_context.verify("dummy-password-1", _DUMMY_HASH)


def create_access_token(user_id: int, token_version: int) -> tuple[str, int]:
    now = datetime.now(UTC)
    expires = now + timedelta(seconds=settings.access_token_ttl)
    payload: dict[str, Any] = {
        "sub": str(user_id),
        "tv": int(token_version),
        "typ": "access",
        "iss": settings.jwt_issuer,
        "aud": settings.jwt_audience,
        "iat": int(now.timestamp()),
        "nbf": int(now.timestamp()),
        "exp": int(expires.timestamp()),
        "jti": secrets.token_urlsafe(16),
    }
    token = jwt.encode(payload, settings.jwt_secret, algorithm="HS256")
    return token, int((expires - now).total_seconds())


def decode_access_token(token: str) -> dict[str, Any]:
    try:
        return jwt.decode(
            token,
            settings.jwt_secret,
            algorithms=["HS256"],
            audience=settings.jwt_audience,
            issuer=settings.jwt_issuer,
            options={
                "require": ["exp", "iat", "sub", "iss", "aud", "tv", "jti", "typ"],
                "verify_signature": True,
                "verify_exp": True,
                "verify_aud": True,
                "verify_iss": True,
            },
            leeway=10,
        )
    except jwt.PyJWTError as exc:
        raise AuthError("Недействительный или истёкший токен") from exc


def fingerprint_hash(fingerprint: str) -> str:
    """Store only a keyed hash of the device fingerprint (no raw device id at rest)."""
    if not isinstance(fingerprint, str) or not _DEVICE_RE.match(fingerprint):
        raise ValueError("Некорректный идентификатор устройства")
    digest = hmac.new(
        settings.jwt_secret.encode("utf-8"),
        f"device:{fingerprint}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return digest


def sanitize_text(value: str, max_len: int = 2000) -> str:
    if not isinstance(value, str):
        raise ValueError("Ожидается текст")
    cleaned = _CONTROL_RE.sub("", value).replace("\r\n", "\n").replace("\r", "\n")
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
    if not cleaned:
        raise ValueError("Пустое сообщение")
    if len(cleaned) > max_len:
        cleaned = cleaned[:max_len].rstrip()
    return cleaned


def redact_secrets(text: str) -> str:
    """Last line of defence: never echo keys/tokens back to a client."""
    if not text:
        return text
    out = _SECRETISH_RE.sub("[redacted]", text)
    for secret in (settings.polza_api_key, settings.jwt_secret, settings.superadmin_password):
        if secret and len(secret) >= 8 and secret in out:
            out = out.replace(secret, "[redacted]")
    return out


def client_ip(request) -> str:
    if settings.trust_proxy:
        forwarded = request.headers.get("x-forwarded-for", "")
        if forwarded:
            candidate = forwarded.split(",")[0].strip()
            if candidate:
                return candidate[:64]
    return (request.client.host if request.client else "unknown")[:64]
