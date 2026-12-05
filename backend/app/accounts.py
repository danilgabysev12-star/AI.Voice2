"""Account helpers: public projections and entitlement checks."""
from __future__ import annotations

import aiosqlite

from .db import fetchone
from .services import plans


def public_user(row: aiosqlite.Row | dict) -> dict:
    return {
        "id": int(row["id"]),
        "phone": row["phone"],
        "role": row["role"],
        "display_name": row["display_name"] or "",
        "created_at": row["created_at"],
        "is_superadmin": row["role"] == "SUPER_ADMIN",
        "is_banned": bool(row["is_banned"]) if "is_banned" in row.keys() else False,
    }


async def entitlements(db: aiosqlite.Connection, user: dict) -> dict:
    plan = await plans.resolve_plan(db, user)
    is_admin = user["role"] == "SUPER_ADMIN"
    trial = await fetchone(
        db, "SELECT id, created_at FROM trial_claims WHERE user_id = ? LIMIT 1", (user["id"],)
    )
    calls = await fetchone(
        db, "SELECT COUNT(*) AS n FROM calls WHERE user_id = ? AND status = 'completed'", (user["id"],)
    )
    sub = None if is_admin else await plans.active_subscription(db, user["id"])
    minutes_total = int(sub["minutes_total"] or 0) if sub else 0
    return {
        "is_admin": is_admin,
        "unlimited": is_admin,
        "minutes_left": None if is_admin else int(plan.get("minutes_left") or 0),
        "minutes_total": None if is_admin else minutes_total,
        "trial_used": trial is not None,
        "trial_available": (not is_admin) and trial is None,
        "trial_claimed_at": trial["created_at"] if trial else None,
        "completed_calls": int(calls["n"] or 0),
        "plan": plan,
        "plan_id": plan["plan_id"],
        "plan_title": plan["title"],
        "calls_per_day": plan["calls_per_day"],
        "calls_today": plan["calls_today"],
        "calls_left": plan["calls_left"],
        "lines": plan["lines"],
    }
