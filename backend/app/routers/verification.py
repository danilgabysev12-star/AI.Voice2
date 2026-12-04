"""Telegram bot webhook: /start <verification_id> and contact sharing."""
from __future__ import annotations

import hmac
import logging
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status

from ..config import normalize_phone, settings
from ..db import execute, fetchone, get_db
from ..services import phone_verification as pv

router = APIRouter(prefix="/api/telegram", tags=["telegram"])
log = logging.getLogger("dvoice.telegram")


def _chat_id(message: dict) -> int | None:
    chat = message.get("chat") or {}
    value = chat.get("id")
    return int(value) if value is not None else None


@router.post("/webhook")
async def telegram_webhook(
    request: Request,
    x_telegram_bot_api_secret_token: str | None = Header(
        default=None, alias="X-Telegram-Bot-Api-Secret-Token"
    ),
    db=Depends(get_db),
):
    if not settings.telegram_webhook_secret:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Telegram webhook is not configured")
    if not x_telegram_bot_api_secret_token or not hmac.compare_digest(
        x_telegram_bot_api_secret_token, settings.telegram_webhook_secret
    ):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Forbidden")
    try:
        update = await request.json()
    except ValueError:
        return {"ok": True}
    message = update.get("message") or {}
    chat_id = _chat_id(message)
    if not chat_id:
        return {"ok": True}

    text = str(message.get("text") or "").strip()
    contact = message.get("contact") or {}

    if text.startswith("/start"):
        parts = text.split(maxsplit=1)
        verification_id = parts[1].strip() if len(parts) > 1 else ""
        row = None
        if verification_id:
            row = await fetchone(
                db,
                "SELECT * FROM phone_verifications WHERE id = ? AND provider = 'telegram'",
                (verification_id,),
            )
        if row is None or row["status"] not in {"pending", "code_sent"}:
            await pv.telegram_text(
                chat_id,
                "Откройте AI.Voice, начните регистрацию и нажмите «Получить код в Telegram».",
            )
            return {"ok": True}
        await execute(
            db,
            "UPDATE phone_verifications SET telegram_chat_id = ? WHERE id = ?",
            (str(chat_id), row["id"]),
        )
        await pv.telegram_prompt(chat_id)
        return {"ok": True}

    if contact:
        phone = str(contact.get("phone_number") or "")
        row = await fetchone(
            db,
            "SELECT * FROM phone_verifications WHERE telegram_chat_id = ? AND provider = 'telegram' "
            "AND status = 'pending' ORDER BY created_at DESC LIMIT 1",
            (str(chat_id),),
        )
        if row is None:
            await pv.telegram_text(chat_id, "Сессия не найдена. Вернитесь на сайт и запросите код заново.")
            return {"ok": True}
        try:
            normalized = normalize_phone(phone)
        except ValueError:
            normalized = ""
        if normalized != row["phone"]:
            await pv.telegram_text(chat_id, "Этот номер не совпадает с номером в заявке. Поделитесь нужным контактом.")
            return {"ok": True}

        code = pv.new_code()
        now = datetime.now(UTC)
        await execute(
            db,
            "UPDATE phone_verifications SET code_hash = ?, attempts = 0, status = 'code_sent', "
            "sent_at = ?, expires_at = ? WHERE id = ?",
            (
                pv.code_digest(row["id"], code),
                now.isoformat(timespec="seconds"),
                (now + timedelta(seconds=pv.CODE_TTL)).isoformat(timespec="seconds"),
                row["id"],
            ),
        )
        if await pv.telegram_code(chat_id, code):
            await pv.telegram_text(chat_id, "Код отправлен. Вернитесь на сайт и введите 6 цифр.")
        else:
            await execute(
                db, "UPDATE phone_verifications SET status = 'failed' WHERE id = ?", (row["id"],)
            )
            await pv.telegram_text(chat_id, "Не удалось отправить код. Попробуйте ещё раз.")
        return {"ok": True}

    await pv.telegram_text(chat_id, "Нажмите «📱 Поделиться контактом», чтобы получить код AI.Voice.")
    return {"ok": True}
