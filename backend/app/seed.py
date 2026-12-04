"""Startup seeding: create / repair the single SUPER_ADMIN account."""
from __future__ import annotations

import logging
import secrets
import string

from .config import ENV_FILE, settings
from .db import execute, fetchone, utcnow
from .security import hash_password, verify_password

log = logging.getLogger("dvoice.seed")


def _gen_password() -> str:
    alphabet = string.ascii_letters + string.digits
    while True:
        value = "".join(secrets.choice(alphabet) for _ in range(8)) + secrets.choice("!@#%*") + "7a"
        if len(value) >= 10:
            return value


def _persist_env_password(password: str) -> None:
    """Write the generated admin password to .env (0600) instead of logging secrets."""
    try:
        text = ENV_FILE.read_text(encoding="utf-8") if ENV_FILE.exists() else ""
        lines = [
            f"SUPERADMIN_PASSWORD={password}" if line.startswith("SUPERADMIN_PASSWORD=") else line
            for line in text.splitlines()
        ]
        if not any(line.startswith("SUPERADMIN_PASSWORD=") for line in lines):
            lines.append(f"SUPERADMIN_PASSWORD={password}")
        ENV_FILE.write_text("\n".join(lines).strip() + "\n", encoding="utf-8")
    except OSError:
        log.warning("Не удалось сохранить пароль SUPER_ADMIN в .env")


async def ensure_superadmin(db) -> dict:
    row = await fetchone(
        db, "SELECT id, role, display_name FROM users WHERE phone = ?", (settings.superadmin_phone,)
    )
    if row:
        if row["role"] != "SUPER_ADMIN":
            await execute(
                db, "UPDATE users SET role = 'SUPER_ADMIN' WHERE id = ?", (row["id"],)
            )
            log.warning("Роль служебного аккаунта восстановлена: SUPER_ADMIN")
        if row["display_name"] in {"", "D.Studio", "D.Voice", "Dvoice", "Voice.AI", "AI.Voice"}:
            await execute(
                db, "UPDATE users SET display_name = 'AI.Voice' WHERE id = ?", (row["id"],)
            )
        # ADMIN_INITIAL_PASSWORD in .env is the source of truth for the VIP login.
        initial = settings.admin_initial_password
        if initial:
            try:
                current = await fetchone(
                    db, "SELECT password_hash FROM users WHERE id = ?", (row["id"],)
                )
                if current is None or not verify_password(initial, current["password_hash"]):
                    await execute(
                        db,
                        "UPDATE users SET password_hash = ?, token_version = token_version + 1 WHERE id = ?",
                        (hash_password(initial, min_length=6), row["id"]),
                    )
                    log.info("Пароль SUPER_ADMIN обновлён из ADMIN_INITIAL_PASSWORD")
                else:
                    log.info("ADMIN_INITIAL_PASSWORD совпадает с текущим паролем SUPER_ADMIN")
            except ValueError as exc:
                log.warning("ADMIN_INITIAL_PASSWORD отклонён: %s", exc)
        return {"created": False, "id": int(row["id"])}

    password = settings.admin_initial_password or settings.superadmin_password
    if len(password) < 6:
        password = _gen_password()
        _persist_env_password(password)
    try:
        password_hash = hash_password(password, min_length=6)
    except ValueError:
        password = _gen_password()
        _persist_env_password(password)
        password_hash = hash_password(password, min_length=6)

    user_id = await execute(
        db,
        "INSERT INTO users(phone, password_hash, role, display_name, is_active, token_version, created_at) "
        "VALUES (?, ?, 'SUPER_ADMIN', 'AI.Voice', 1, 0, ?)",
        (settings.superadmin_phone, password_hash, utcnow()),
    )
    log.info("SUPER_ADMIN создан для номера %s (пароль хранится в .env)", settings.superadmin_phone)
    return {"created": True, "id": user_id}
