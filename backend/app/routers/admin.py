"""SUPER_ADMIN console: payment approval, prompts, stats, users, audit."""
from __future__ import annotations

import re
from pathlib import Path

import aiosqlite
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status

from ..catalog import SERVICE_BY_ID
from ..config import AUTH_ENABLED, mask_phone, normalize_phone, settings
from ..db import audit, execute, fetchone, fetchall, get_db, get_setting, utcnow
from ..deps import require_admin
from ..ratelimit import limiter
from ..schemas import OrderReview, PromptUpdate
from ..security import client_ip
from ..services import admin_password, tts

router = APIRouter(prefix="/api/admin", tags=["admin"])


@router.get("/stats")
async def stats(admin: dict = Depends(require_admin), db: aiosqlite.Connection = Depends(get_db)):
    def scalar(row) -> int:
        return int(next(iter(dict(row).values())) or 0)

    users = scalar(await fetchone(db, "SELECT COUNT(*) AS n FROM users"))
    trials = scalar(await fetchone(db, "SELECT COUNT(*) AS n FROM trial_claims"))
    calls = scalar(await fetchone(db, "SELECT COUNT(*) AS n FROM calls"))
    pending = scalar(
        await fetchone(db, "SELECT COUNT(*) AS n FROM orders WHERE status = 'submitted'")
    )
    confirmed = scalar(
        await fetchone(db, "SELECT COUNT(*) AS n FROM orders WHERE status = 'confirmed'")
    )
    revenue = scalar(
        await fetchone(
            db, "SELECT COALESCE(SUM(amount), 0) AS n FROM orders WHERE status = 'confirmed'"
        )
    )
    return {
        "users": users,
        "trials_used": trials,
        "calls": calls,
        "orders_pending": pending,
        "orders_confirmed": confirmed,
        "revenue_confirmed": revenue,
        "ai_configured": bool(settings.polza_api_key),
    }


@router.get("/orders")
async def list_orders(
    status_filter: str = Query(default="submitted", alias="status", pattern=r"^(pending|submitted|confirmed|rejected|all)$"),
    admin: dict = Depends(require_admin),
    db: aiosqlite.Connection = Depends(get_db),
):
    if status_filter == "all":
        rows = await fetchall(
            db,
            "SELECT o.*, u.phone FROM orders o JOIN users u ON u.id = o.user_id "
            "ORDER BY o.id DESC LIMIT 100",
        )
    else:
        rows = await fetchall(
            db,
            "SELECT o.*, u.phone FROM orders o JOIN users u ON u.id = o.user_id "
            "WHERE o.status = ? ORDER BY o.id DESC LIMIT 100",
            (status_filter,),
        )
    return {
        "orders": [
            {
                "public_id": r["public_id"],
                "service_id": r["service_id"],
                "title": r["service_title"],
                "amount": r["amount"],
                "quantity": r["quantity"],
                "unit": (SERVICE_BY_ID.get(r["service_id"]) or {}).get("unit", "раз"),
                "bank": r["bank"],
                "status": r["status"],
                "phone": mask_phone(r["phone"]),
                "created_at": r["created_at"],
                "submitted_at": r["submitted_at"],
            }
            for r in rows
        ]
    }


async def _review(
    db: aiosqlite.Connection,
    admin: dict,
    public_id: str,
    accept: bool,
    reason: str,
    ip: str,
) -> dict:
    await db.execute("BEGIN IMMEDIATE")
    try:
        row = await fetchone(db, "SELECT * FROM orders WHERE public_id = ?", (public_id,))
        if row is None:
            await db.rollback()
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Заказ не найден")
        if row["status"] == "confirmed":
            await db.rollback()
            return {"ok": True, "status": "confirmed", "already": True}
        if row["status"] not in {"submitted", "pending"}:
            await db.rollback()
            raise HTTPException(status.HTTP_409_CONFLICT, "Заказ нельзя изменить в этом статусе")

        new_status = "confirmed" if accept else "rejected"
        await db.execute(
            "UPDATE orders SET status = ?, reviewed_at = ?, reviewed_by = ? WHERE id = ?",
            (new_status, utcnow(), admin["id"], row["id"]),
        )
        if accept:
            service = SERVICE_BY_ID.get(row["service_id"])
            minutes = int(service["minutes"]) if service else 0
            has_plan = bool(service and (service.get("calls_per_day") or service.get("kind") == "tariff"))
            if minutes > 0 or has_plan:
                await db.execute(
                    "INSERT INTO subscriptions(user_id, service_id, order_id, minutes_total, "
                    "minutes_left, active, created_at) VALUES (?, ?, ?, ?, ?, 1, ?)",
                    (row["user_id"], row["service_id"], row["id"], minutes, minutes, utcnow()),
                )
        await db.commit()
    except BaseException:
        if db.in_transaction:
            await db.rollback()
        raise

    await audit(
        db,
        admin["id"],
        "order.confirm" if accept else "order.reject",
        f"order={public_id} reason={reason[:200]}",
        ip,
    )
    return {"ok": True, "status": new_status, "public_id": public_id}


@router.post("/orders/{public_id}/confirm")
@limiter.limit("60/minute")
async def confirm_order(
    request: Request,
    public_id: str,
    admin: dict = Depends(require_admin),
    db: aiosqlite.Connection = Depends(get_db),
):
    return await _review(db, admin, public_id, True, "", client_ip(request))


@router.post("/orders/{public_id}/reject")
@limiter.limit("60/minute")
async def reject_order(
    request: Request,
    public_id: str,
    payload: OrderReview,
    admin: dict = Depends(require_admin),
    db: aiosqlite.Connection = Depends(get_db),
):
    return await _review(db, admin, public_id, False, payload.reason, client_ip(request))


@router.get("/users")
async def list_users(admin: dict = Depends(require_admin), db: aiosqlite.Connection = Depends(get_db)):
    rows = await fetchall(
        db,
        "SELECT id, phone, role, display_name, is_active, is_banned, ban_reason, created_at "
        "FROM users ORDER BY id DESC LIMIT 200",
    )
    return {
        "users": [
            {
                "id": r["id"],
                "phone": mask_phone(r["phone"]),
                "role": r["role"],
                "display_name": r["display_name"],
                "is_active": bool(r["is_active"]),
                "is_banned": bool(r["is_banned"]),
                "ban_reason": r["ban_reason"] or "",
                "created_at": r["created_at"],
            }
            for r in rows
        ]
    }


@router.get("/prompts")
async def get_prompts(
    admin: dict = Depends(require_admin), db: aiosqlite.Connection = Depends(get_db)
):
    return {
        "support_prompt": await get_setting(db, "support_prompt"),
        "call_prompt": await get_setting(db, "call_prompt"),
    }


@router.put("/prompts")
@limiter.limit("20/minute")
async def update_prompts(
    request: Request,
    payload: PromptUpdate,
    admin: dict = Depends(require_admin),
    db: aiosqlite.Connection = Depends(get_db),
):
    await execute(
        db,
        "INSERT INTO settings(key, value) VALUES ('support_prompt', ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (payload.support_prompt,),
    )
    await execute(
        db,
        "INSERT INTO settings(key, value) VALUES ('call_prompt', ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (payload.call_prompt,),
    )
    await audit(db, admin["id"], "prompts.update", "", client_ip(request))
    return {"ok": True}


@router.get("/audit")
async def audit_log(
    admin: dict = Depends(require_admin), db: aiosqlite.Connection = Depends(get_db)
):
    rows = await fetchall(
        db,
        "SELECT id, actor_id, action, detail, ip, created_at FROM audit_log "
        "ORDER BY id DESC LIMIT 100",
    )
    return {"events": [dict(r) for r in rows]}


@router.get("/password/status")
async def password_status(
    admin: dict = Depends(require_admin), db: aiosqlite.Connection = Depends(get_db)
):
    path = settings.admin_password_file
    return {
        "rotated_at": await get_setting(db, "admin_password_rotated_at", ""),
        "rotated_date": await get_setting(db, "admin_password_rotated_date", ""),
        "file": str(path),
        "file_exists": path.is_file(),
        "telegram_configured": bool(settings.telegram_bot_token and settings.admin_telegram_id),
        "next_rotation": "00:00 (каждые 24 часа)",
    }


@router.post("/password/rotate")
@limiter.limit("5/hour")
async def rotate_password(
    request: Request,
    admin: dict = Depends(require_admin),
    db: aiosqlite.Connection = Depends(get_db),
):
    """Manual rotation. Returns the new password once and ends other sessions."""
    if not AUTH_ENABLED:
        # Demo cabinet: anyone who opens the link is the guest administrator,
        # so the owner's real credential can never be rotated or revealed here.
        # Switching AUTH_ENABLED=true restores this route unchanged.
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Демо-режим: смена пароля доступна после включения AUTH_ENABLED=true",
        )
    try:
        result = await admin_password.rotate_admin_password(db, reason="manual")
    except RuntimeError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    await audit(db, admin["id"], "admin.password.rotate.manual", "", client_ip(request))
    return result


@router.get("/password/current")
async def current_password(admin: dict = Depends(require_admin)):
    """Current password of the day for the account page (SUPER_ADMIN only)."""
    if not AUTH_ENABLED:
        # Never hand the real administrator password to an anonymous visitor
        # of the public demo cabinet.
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Демо-режим: пароль скрыт. Включите AUTH_ENABLED=true.",
        )
    path = settings.admin_password_file
    if not path.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Файл пароля не найден")
    text = path.read_text(encoding="utf-8")
    match = re.search(r"Пароль:\s*(\S+)", text)
    if not match:
        raise HTTPException(status.HTTP_409_CONFLICT, "Пароль не найден в файле")
    updated = re.search(r"Обновлён:\s*(.+)", text)
    return {
        "password": match.group(1),
        "updated_at": updated.group(1).strip() if updated else "",
        "file": str(path),
        "next_rotation": "00:00 (каждые 24 часа)",
    }


@router.post("/revoke-sessions")
@limiter.limit("30/hour")
async def revoke_sessions(
    request: Request,
    admin: dict = Depends(require_admin),
    db: aiosqlite.Connection = Depends(get_db),
):
    """Force-logout: bump `token_version` so every issued JWT dies at once.

    Body is optional JSON: `{"user_id": 12}`, `{"phone": "+7..."}` or
    `{"all": true}` (default). `all` never touches the acting SUPER_ADMIN, so
    the admin who pressed the button stays signed in.
    """
    body: dict = {}
    try:
        raw = await request.json()
        if isinstance(raw, dict):
            body = raw
    except Exception:  # noqa: BLE001 - an empty body means "all"
        body = {}

    target_id = 0
    try:
        target_id = int(body.get("user_id") or 0)
    except (TypeError, ValueError):
        target_id = 0
    target_phone = str(body.get("phone") or "").strip()
    if target_phone:
        try:
            target_phone = normalize_phone(target_phone)
        except ValueError as exc:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc

    if target_id or target_phone:
        row = await fetchone(
            db,
            "SELECT id, phone FROM users WHERE id = ?" if target_id else "SELECT id, phone FROM users WHERE phone = ?",
            (target_id or target_phone,),
        )
        if row is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Пользователь не найден")
        await execute(
            db,
            "UPDATE users SET token_version = token_version + 1 WHERE id = ?",
            (int(row["id"]),),
        )
        await audit(
            db,
            admin["id"],
            "auth.sessions.revoke",
            f"user_id={row['id']}",
            client_ip(request),
        )
        return {"ok": True, "revoked": 1, "user_id": int(row["id"])}

    await execute(
        db,
        "UPDATE users SET token_version = token_version + 1 WHERE id != ?",
        (int(admin["id"]),),
    )
    await audit(db, admin["id"], "auth.sessions.revoke_all", "", client_ip(request))
    return {"ok": True, "revoked": "all", "kept_user_id": int(admin["id"])}
