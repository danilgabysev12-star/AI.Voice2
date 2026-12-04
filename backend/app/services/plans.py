"""Plan resolution: tariffs, daily call limits and simultaneous lines.

The limits live in ``catalog.PLAN_LIMITS`` and are enforced server-side. The
client only renders what the API reports, so a modified browser cannot unlock
extra lines or calls.
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

from ..catalog import ADMIN_LINES, PLAN_LIMITS, plan_for
from ..config import settings
from ..db import fetchone


def today_start_iso() -> str:
    """Local midnight as an ISO timestamp in UTC (works for SQLite and PG)."""
    now = datetime.now().astimezone()
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    return start.astimezone(UTC).isoformat(timespec="seconds")


async def active_subscription(db, user_id: int):
    """Newest active plan subscription, independent of legacy minute balance."""
    return await fetchone(
        db,
        "SELECT * FROM subscriptions WHERE user_id = ? AND active = 1 "
        "ORDER BY id DESC LIMIT 1",
        (user_id,),
    )


async def calls_today(db, user_id: int) -> int:
    row = await fetchone(
        db,
        "SELECT COUNT(*) AS n FROM calls WHERE user_id = ? AND started_at >= ?",
        (user_id, today_start_iso()),
    )
    return int(row["n"] or 0) if row else 0


async def trial_used(db, user_id: int, phone: str = "") -> bool:
    if phone:
        row = await fetchone(
            db, "SELECT id FROM trial_claims WHERE user_id = ? OR phone = ? LIMIT 1", (user_id, phone)
        )
    else:
        row = await fetchone(db, "SELECT id FROM trial_claims WHERE user_id = ? LIMIT 1", (user_id,))
    return row is not None


async def resolve_plan(db, user: dict) -> dict:
    """Return the effective plan for this user with limits and today's usage."""
    user_id = int(user["id"])
    is_admin = user["role"] == "SUPER_ADMIN"
    sub = None if is_admin else await active_subscription(db, user_id)
    used = await calls_today(db, user_id)

    if is_admin:
        return {
            "plan_id": "admin",
            "title": "SUPER_ADMIN · безлимит",
            "calls_per_day": 1_000_000,
            "lines": ADMIN_LINES,
            "calls_today": used,
            "calls_left": 1_000_000,
            "unlimited": True,
            "is_trial": False,
            "minutes_left": None,
            "subscription_id": None,
        }

    if sub is not None:
        service_id = str(sub["service_id"] or "")
        plan_id = plan_for(service_id)
        if plan_id not in PLAN_LIMITS:
            plan_id = "legacy"
        limits = PLAN_LIMITS.get(plan_id)
        if limits is None:
            limits = {"calls_per_day": 50, "lines": 2}
        title = {
            "freelancer": "Фрилансер",
            "business": "Бизнес Pro",
            "enterprise": "Enterprise Premium",
            "trial": "Тест-драйв",
            "legacy": "Архивный тариф",
        }.get(plan_id, plan_id)
        return {
            "plan_id": plan_id,
            "title": title,
            "calls_per_day": int(limits["calls_per_day"]),
            "lines": int(limits["lines"]),
            "calls_today": used,
            "calls_left": max(0, int(limits["calls_per_day"]) - used),
            "unlimited": False,
            "is_trial": False,
            "minutes_left": int(sub["minutes_left"] or 0),
            "subscription_id": int(sub["id"]),
        }

    if not await trial_used(db, user_id, user.get("phone", "")):
        limits = PLAN_LIMITS["trial"]
        return {
            "plan_id": "trial",
            "title": "Тест-драйв",
            "calls_per_day": int(limits["calls_per_day"]),
            "lines": int(limits["lines"]),
            "calls_today": used,
            "calls_left": max(0, int(limits["calls_per_day"]) - used),
            "unlimited": False,
            "is_trial": True,
            "minutes_left": 0,
            "subscription_id": None,
        }

    return {
        "plan_id": "none",
        "title": "Тариф не подключён",
        "calls_per_day": 0,
        "lines": 0,
        "calls_today": used,
        "calls_left": 0,
        "unlimited": False,
        "is_trial": False,
        "minutes_left": 0,
        "subscription_id": None,
    }


def next_midnight_seconds() -> int:
    now = datetime.now().astimezone()
    tomorrow = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return max(1, int((tomorrow - now).total_seconds()))
