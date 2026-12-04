"""Daily SUPER_ADMIN password rotation + Telegram delivery.

The new password is written to ``d_voice_app/current_admin_pass.txt`` (owner
readable) and sent to ``ADMIN_TELEGRAM_ID`` when the bot token is configured.
Only a bcrypt hash is stored in the database.
"""
from __future__ import annotations

import logging
import secrets
import string
from datetime import datetime

import httpx

from ..config import settings
from ..db import audit, execute, fetchone, get_setting, utcnow
from ..security import hash_password

log = logging.getLogger("aivoice.admin-password")

PASSWORD_ALPHABET = string.ascii_letters + string.digits + "!@#%*+-?"
SETTING_DATE = "admin_password_rotated_date"
SETTING_AT = "admin_password_rotated_at"


def generate_password(length: int = 16) -> str:
    while True:
        body = "".join(secrets.choice(PASSWORD_ALPHABET) for _ in range(length - 4))
        value = body + secrets.choice(string.ascii_uppercase) + secrets.choice(string.digits) + "7a!"
        if 12 <= len(value) <= 72:
            return value


def write_password_file(password: str) -> str:
    path = settings.admin_password_file
    stamp = datetime.now().astimezone().isoformat(timespec="seconds")
    text = (
        "AI.Voice · SUPER_ADMIN\n"
        f"Номер: +7 924 162-83-05\n"
        f"Пароль: {password}\n"
        f"Обновлён: {stamp}\n"
        "\nПароль меняется автоматически каждые 24 часа в 00:00.\n"
    )
    for target in (path, path.parent / "МОЙ_ПАРОЛЬ.txt"):
        target.write_text(text, encoding="utf-8")
        try:
            target.chmod(0o600)
        except OSError:
            pass
    update_show_admin(password, stamp)
    return str(path)


def update_show_admin(password: str, stamp: str) -> None:
    """Keep show_admin.bat usable without opening the text files."""
    bat = settings.admin_password_file.parent / "show_admin.bat"
    content = (
        "@echo off\r\n"
        "chcp 65001 >nul\r\n"
        "title AI.Voice - VIP login\r\n"
        "echo ============================================\r\n"
        "echo   AI.Voice - SUPER_ADMIN\r\n"
        "echo   Login:    79241628305\r\n"
        f"echo   Password: {password}\r\n"
        f"echo   Updated:  {stamp}\r\n"
        "echo ============================================\r\n"
        "echo   Files: current_admin_pass.txt / МОЙ_ПАРОЛЬ.txt\r\n"
        "echo   Auto-rotation: every day at 00:00\r\n"
        "echo.\r\n"
        "pause\r\n"
    )
    bat.write_bytes(content.encode("utf-8"))


async def send_telegram(password: str) -> bool:
    token = settings.telegram_bot_token
    chat_id = settings.admin_telegram_id
    if not token or not chat_id:
        return False
    text = (
        "🔐 AI.Voice · новый пароль SUPER_ADMIN\n"
        f"Номер: +7 924 162-83-05\n"
        f"Пароль: {password}\n"
        "Действует до следующей полуночи."
    )
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            response = await client.post(
                f"https://api.telegram.org/bot{token}/sendMessage",
                json={"chat_id": chat_id, "text": text},
            )
        if response.status_code != 200:
            log.warning("telegram password delivery failed: HTTP %s", response.status_code)
            return False
        return True
    except httpx.HTTPError as exc:
        log.warning("telegram password delivery error: %s", type(exc).__name__)
        return False


async def rotate_admin_password(db, reason: str = "manual") -> dict:
    """Generate a new password, update the hash and invalidate other sessions."""
    row = await fetchone(
        db, "SELECT id FROM users WHERE phone = ?", (settings.superadmin_phone,)
    )
    if row is None:
        raise RuntimeError("SUPER_ADMIN не найден")
    password = generate_password()
    password_hash = hash_password(password, min_length=6)
    await execute(
        db,
        "UPDATE users SET password_hash = ?, token_version = token_version + 1, is_active = 1 "
        "WHERE id = ?",
        (password_hash, row["id"]),
    )
    await execute(
        db,
        "INSERT INTO settings(key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (SETTING_DATE, datetime.now().astimezone().date().isoformat()),
    )
    await execute(
        db,
        "INSERT INTO settings(key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (SETTING_AT, utcnow()),
    )
    path = write_password_file(password)
    delivered = await send_telegram(password)
    await audit(db, int(row["id"]), "admin.password.rotate", f"reason={reason} telegram={delivered}", "")
    log.info("SUPER_ADMIN password rotated (%s), telegram=%s", reason, delivered)
    return {
        "ok": True,
        "password": password,
        "file": path,
        "telegram": delivered,
        "rotated_at": utcnow(),
        "reason": reason,
    }


async def ensure_daily_rotation(db) -> dict | None:
    """Rotate once per local calendar day (the loop calls this every minute)."""
    today = datetime.now().astimezone().date().isoformat()
    last = await get_setting(db, SETTING_DATE, "")
    if last == today:
        return None
    return await rotate_admin_password(db, reason="daily")
