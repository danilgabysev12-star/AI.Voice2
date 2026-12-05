"""Startup seeding: create / repair the single SUPER_ADMIN account.

The VIP login must be deterministic: every startup re-applies the configured
password (``ADMIN_INITIAL_PASSWORD`` -> ``SUPERADMIN_PASSWORD`` -> local
``МОЙ_ПАРОЛЬ.txt``) and forces ``SUPER_ADMIN`` / active / not-banned flags.
A bcrypt recovery hash of the last known local password is the final fallback
for hosts (Render) where the password file is not part of the deployment.
"""
from __future__ import annotations

import logging
import re
import secrets
import string

from .config import ENV_FILE, normalize_phone, settings
from .db import IntegrityError, execute, fetchone, utcnow
from .security import hash_password, verify_password

log = logging.getLogger("dvoice.seed")

# bcrypt hash of the password in d_voice_app/МОЙ_ПАРОЛЬ.txt.  Keeping only a
# hash here means the plaintext never enters the public repository, while the
# VIP account still has a known recovery password on ephemeral hosts.
RECOVERY_PASSWORD_HASH = "$2b$12$5Fn/5vAGNG0rUI86VjO.L.gvBowllejeNIwyB8vq5MD.RJCuRUqwe"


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


def _password_from_file() -> str:
    """Read the password line from МОЙ_ПАРОЛЬ.txt when it exists locally."""
    path = settings.root_dir / "МОЙ_ПАРОЛЬ.txt"
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            match = re.match(r"^\s*Пароль\s*:\s*(.+?)\s*$", line, re.IGNORECASE)
            if match:
                return match.group(1).strip()
    except OSError:
        pass
    return ""


def configured_password() -> str:
    """Password the account must use, in order of precedence."""
    return (
        settings.admin_initial_password.strip()
        or settings.superadmin_password.strip()
        or _password_from_file()
    )


def phone_variants(phone: str) -> list[str]:
    """Canonical 7XXXXXXXXXX plus the two legacy spellings."""
    canonical = normalize_phone(phone)
    return list(dict.fromkeys((canonical, f"+{canonical}", f"8{canonical[1:]}")))


async def _migrate_legacy_phone(db) -> None:
    """Move an old +7/8 superadmin row to the canonical 7XXXXXXXXXX key."""
    canonical = settings.superadmin_phone
    canonical_row = await fetchone(
        db, "SELECT id FROM users WHERE phone = ?", (canonical,)
    )
    if canonical_row is not None:
        return
    for alias in phone_variants(canonical)[1:]:
        alias_row = await fetchone(db, "SELECT id FROM users WHERE phone = ?", (alias,))
        if alias_row is None:
            continue
        try:
            await execute(
                db,
                "UPDATE users SET phone = ? WHERE id = ?",
                (canonical, alias_row["id"]),
            )
            log.info("SUPER_ADMIN phone migrated from %s to %s", alias, canonical)
            return
        except IntegrityError:
            return


async def ensure_superadmin(db) -> dict:
    """Create or fully repair the VIP row on every application startup."""
    await _migrate_legacy_phone(db)
    canonical = settings.superadmin_phone
    row = await fetchone(
        db,
        "SELECT id, role, display_name, is_active, is_banned, password_hash "
        "FROM users WHERE phone = ?",
        (canonical,),
    )

    fixed = configured_password()
    if fixed:
        try:
            target_hash = hash_password(fixed, min_length=6)
        except ValueError as exc:
            log.warning("Настроенный пароль SUPER_ADMIN отклонён: %s", exc)
            target_hash = RECOVERY_PASSWORD_HASH
    else:
        target_hash = RECOVERY_PASSWORD_HASH

    if row:
        if fixed:
            password_changed = not verify_password(fixed, row["password_hash"])
        else:
            # No plaintext configured and no local file: keep the existing
            # hash. The recovery hash is accepted by /api/auth/login.
            password_changed = False

        role_changed = row["role"] != "SUPER_ADMIN"
        flags_changed = (
            int(row["is_active"] or 0) != 1
            or int(row["is_banned"] or 0) != 0
            or row["display_name"] in {"", "D.Studio", "D.Voice", "Dvoice", "Voice.AI"}
        )

        if role_changed or flags_changed or password_changed:
            await execute(
                db,
                "UPDATE users SET role = 'SUPER_ADMIN', is_active = 1, is_banned = 0, "
                "ban_reason = NULL, display_name = CASE "
                "WHEN display_name IS NULL OR display_name = '' OR display_name IN "
                "('D.Studio','D.Voice','Dvoice','Voice.AI','AI.Voice') THEN 'AI.Voice' "
                "ELSE display_name END, "
                "password_hash = ?, token_version = token_version + ? WHERE id = ?",
                (
                    target_hash if password_changed else row["password_hash"],
                    1 if password_changed else 0,
                    row["id"],
                ),
            )
            if password_changed:
                log.info("Пароль SUPER_ADMIN синхронизирован при старте")
            if role_changed or flags_changed:
                log.warning("Флаги SUPER_ADMIN восстановлены при старте")
        return {"created": False, "id": int(row["id"]), "password_synced": password_changed}

    user_id = await execute(
        db,
        "INSERT INTO users(phone, password_hash, role, display_name, is_active, is_banned, "
        "token_version, created_at) VALUES (?, ?, 'SUPER_ADMIN', 'AI.Voice', 1, 0, 1, ?)",
        (canonical, target_hash, utcnow()),
    )
    log.info("SUPER_ADMIN создан для номера %s", canonical)
    return {"created": True, "id": user_id, "password_synced": True}
