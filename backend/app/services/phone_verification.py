"""Phone verification providers: Telegram (free), SMS.ru, Flash Call (stub), dev.

The 6-digit code is never stored in plain text: only an HMAC digest is kept.
Telegram flow uses a deep link with a one-time verification id, then the bot
receives the shared contact and sends the code to that chat.
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import secrets

import httpx

from ..config import settings

log = logging.getLogger("dvoice.verify")

CODE_TTL = 300
LINK_TTL = 900
MAX_ATTEMPTS = 3
CODE_LENGTH = 6


def resolve_provider() -> str:
    requested = settings.phone_verification_provider
    if requested in {"telegram", "sms_ru", "flash_call", "dev"}:
        if requested == "telegram" and settings.telegram_bot_token and settings.telegram_bot_username:
            return "telegram"
        if requested == "sms_ru" and settings.sms_ru_api_key:
            return "sms_ru"
        if requested == "flash_call" and settings.flash_call_api_key:
            return "flash_call"
        if requested == "dev" and not settings.is_production:
            return "dev"
        return ""
    if settings.telegram_bot_token and settings.telegram_bot_username:
        return "telegram"
    if settings.sms_ru_api_key:
        return "sms_ru"
    if settings.flash_call_api_key:
        return "flash_call"
    if not settings.is_production:
        return "dev"
    return ""


def new_code() -> str:
    return f"{secrets.randbelow(1_000_000):06d}"


def code_digest(verification_id: str, code: str) -> str:
    return hmac.new(
        settings.jwt_secret.encode("utf-8"),
        f"verify:{verification_id}:{code}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def code_matches(verification_id: str, code: str, expected: str) -> bool:
    return hmac.compare_digest(code_digest(verification_id, code), expected or "")


def telegram_url(verification_id: str) -> str:
    if not settings.telegram_bot_username:
        return ""
    return f"https://t.me/{settings.telegram_bot_username}?start={verification_id}"


async def _telegram(method: str, payload: dict) -> bool:
    if not settings.telegram_bot_token:
        return False
    url = f"https://api.telegram.org/bot{settings.telegram_bot_token}/{method}"
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            response = await client.post(url, json=payload)
        if response.status_code != 200:
            log.warning("telegram %s status=%s", method, response.status_code)
            return False
        return bool(response.json().get("ok"))
    except (httpx.HTTPError, ValueError) as exc:
        log.warning("telegram %s error: %s", method, type(exc).__name__)
        return False


async def telegram_prompt(chat_id: str | int) -> bool:
    return await _telegram(
        "sendMessage",
        {
            "chat_id": chat_id,
            "text": "Нажмите кнопку ниже, чтобы поделиться номером и получить код AI.Voice.",
            "reply_markup": {
                "keyboard": [[{"text": "📱 Поделиться контактом", "request_contact": True}]],
                "resize_keyboard": True,
                "one_time_keyboard": True,
            },
        },
    )


async def telegram_code(chat_id: str | int, code: str) -> bool:
    return await _telegram(
        "sendMessage",
        {
            "chat_id": chat_id,
            "text": f"Код подтверждения AI.Voice: {code}\nДействует 5 минут. Никому его не сообщайте.",
        },
    )


async def telegram_text(chat_id: str | int, text: str) -> bool:
    return await _telegram("sendMessage", {"chat_id": chat_id, "text": text})


async def send_sms_ru(phone: str, code: str) -> bool:
    if not settings.sms_ru_api_key:
        return False
    params = {
        "api_id": settings.sms_ru_api_key,
        "to": phone,
        "msg": f"AI.Voice: код подтверждения {code}. Действует 5 минут.",
        "json": "1",
    }
    if settings.sms_ru_sender:
        params["from"] = settings.sms_ru_sender
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            response = await client.get("https://sms.ru/sms/send", params=params)
        data = response.json()
        return response.status_code == 200 and data.get("status") == "OK"
    except (httpx.HTTPError, ValueError) as exc:
        log.warning("sms_ru error: %s", type(exc).__name__)
        return False


async def flash_call(phone: str, code: str) -> bool:
    """Future paid provider: expected POST {phone, code, sender} -> 2xx."""
    if not settings.flash_call_api_key or not settings.flash_call_api_url:
        return False
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            response = await client.post(
                settings.flash_call_api_url,
                json={"phone": phone, "code": code, "sender": settings.flash_call_sender},
                headers={"Authorization": f"Bearer {settings.flash_call_api_key}"},
            )
        return 200 <= response.status_code < 300
    except httpx.HTTPError as exc:
        log.warning("flash_call error: %s", type(exc).__name__)
        return False


async def deliver(provider: str, phone: str, code: str, chat_id: str | None = None) -> bool:
    if provider == "telegram":
        return await telegram_code(chat_id or "", code)
    if provider == "sms_ru":
        return await send_sms_ru(phone, code)
    if provider == "flash_call":
        return await flash_call(phone, code)
    return True  # dev: code is returned to the local client
