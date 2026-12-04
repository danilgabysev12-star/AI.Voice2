"""Print the local SUPER_ADMIN credentials (never commit this)."""
from __future__ import annotations

from pathlib import Path

from dotenv import dotenv_values

ENV_FILE = Path(__file__).resolve().parent.parent / ".env"
values = dotenv_values(ENV_FILE)

phone = values.get("SUPERADMIN_PHONE") or "79241628305"
initial = (values.get("ADMIN_INITIAL_PASSWORD") or "").strip()
password = initial or values.get("SUPERADMIN_PASSWORD") or ""

print("AI.Voice — локальный SUPER_ADMIN")
print("  номер :", phone)
print("  пароль:", password or "(не задан — перезапустите сервер, пароль создастся в .env)")
if initial:
    print("  источник: ADMIN_INITIAL_PASSWORD (применяется при каждом старте)")
print()
print("Откройте http://127.0.0.1:8000 → Войти. Никому не пересылайте этот пароль.")
