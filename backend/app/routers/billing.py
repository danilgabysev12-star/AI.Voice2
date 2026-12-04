"""Catalog, SBP orders and payment submission."""
from __future__ import annotations

import secrets
import string

import aiosqlite
from fastapi import APIRouter, Depends, HTTPException, Request, status

from ..catalog import (
    BRAND_NAME,
    BRAND_TAGLINE,
    MAX_QUANTITY,
    OPENING_PRESETS,
    SBP_BANK_CHOICES,
    SERVICE_BY_ID,
    SERVICES,
    price_for,
)
from ..config import settings
from ..db import audit, execute, fetchone, fetchall, get_db, utcnow
from ..deps import get_current_user
from ..ratelimit import limiter
from ..schemas import OrderCreate
from ..security import client_ip

router = APIRouter(prefix="/api", tags=["billing"])

PUBLIC_ID_ALPHABET = string.ascii_uppercase + string.digits
PUBLIC_ID_ALPHABET = PUBLIC_ID_ALPHABET.translate(str.maketrans("", "", "O0I1"))


def _new_public_id() -> str:
    return "DV-" + "".join(secrets.choice(PUBLIC_ID_ALPHABET) for _ in range(6))


@router.get("/catalog")
async def catalog():
    return {
        "services": [{k: v for k, v in item.items() if k != "sort"} for item in SERVICES],
        "sbp_phone": settings.sbp_phone,
        "banks": list(SBP_BANK_CHOICES),
        "max_quantity": MAX_QUANTITY,
        "trial": {
            "seconds": settings.trial_max_seconds,
            "turns": settings.trial_max_turns,
            "calls": 1,
        },
        "brand": {
            "name": BRAND_NAME,
            "tagline": BRAND_TAGLINE,
        },
        "openings": OPENING_PRESETS,
    }


@router.post("/orders")
@limiter.limit("10/hour")
async def create_order(
    request: Request,
    payload: OrderCreate,
    user: dict = Depends(get_current_user),
    db: aiosqlite.Connection = Depends(get_db),
):
    service = SERVICE_BY_ID.get(payload.service_id)
    if service is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Услуга не найдена")
    if int(service["price"]) <= 0:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Эта услуга не требует оплаты")

    quantity = 1
    if service.get("quantity"):
        quantity = max(1, min(MAX_QUANTITY, int(payload.quantity)))
    elif payload.quantity != 1:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, "Для этой услуги количество не выбирается"
        )
    amount = price_for(service, quantity)

    public_id = _new_public_id()
    for _ in range(4):
        exists = await fetchone(db, "SELECT 1 FROM orders WHERE public_id = ?", (public_id,))
        if not exists:
            break
        public_id = _new_public_id()

    order_id = await execute(
        db,
        "INSERT INTO orders(public_id, user_id, service_id, service_title, amount, quantity, bank, comment, "
        "status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?)",
        (
            public_id,
            user["id"],
            service["id"],
            service["title"],
            amount,
            quantity,
            payload.bank,
            f"AI.Voice {public_id}",
            utcnow(),
        ),
    )
    await audit(db, user["id"], "order.create", f"order={public_id} qty={quantity}", client_ip(request))
    return {
        "order": {
            "id": order_id,
            "public_id": public_id,
            "service_id": service["id"],
            "title": service["title"],
            "unit_price": int(service["price"]),
            "quantity": quantity,
            "unit": service.get("unit", "раз"),
            "amount": amount,
            "bank": payload.bank,
            "status": "pending",
            "comment": public_id,
        },
        "sbp": {
            "phone": settings.sbp_phone,
            "comment": public_id,
            "amount": amount,
            "recipient": "AI.Voice",
        },
    }


@router.post("/orders/{public_id}/submit")
@limiter.limit("20/hour")
async def submit_order(
    request: Request,
    public_id: str,
    user: dict = Depends(get_current_user),
    db: aiosqlite.Connection = Depends(get_db),
):
    row = await fetchone(
        db, "SELECT * FROM orders WHERE public_id = ? AND user_id = ?", (public_id, user["id"])
    )
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Заказ не найден")
    if row["status"] in {"submitted", "confirmed"}:
        return {"ok": True, "status": row["status"]}
    if row["status"] == "rejected":
        raise HTTPException(status.HTTP_409_CONFLICT, "Заказ отклонён, создайте новый")
    await execute(
        db,
        "UPDATE orders SET status = 'submitted', submitted_at = ? WHERE id = ? AND status = 'pending'",
        (utcnow(), row["id"]),
    )
    await audit(db, user["id"], "order.submit", f"order={public_id}", client_ip(request))
    return {"ok": True, "status": "submitted"}


@router.get("/orders/mine")
async def my_orders(
    user: dict = Depends(get_current_user), db: aiosqlite.Connection = Depends(get_db)
):
    rows = await fetchall(
        db,
        "SELECT public_id, service_id, service_title, amount, quantity, bank, status, created_at, submitted_at "
        "FROM orders WHERE user_id = ? ORDER BY id DESC LIMIT 40",
        (user["id"],),
    )
    orders = []
    for row in rows:
        item = dict(row)
        service = SERVICE_BY_ID.get(item["service_id"]) or {}
        item["unit"] = service.get("unit", "раз")
        orders.append(item)
    return {"orders": orders}
