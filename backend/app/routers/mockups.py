"""Demo website mockups: visual previews only, gated behind auth + rate limit."""
from __future__ import annotations

import secrets

import aiosqlite
from fastapi import APIRouter, Depends, HTTPException, Request, status

from ..db import audit, execute, fetchall, get_db, utcnow
from ..deps import get_current_user
from ..ratelimit import limiter
from ..schemas import MockupRequest
from ..security import client_ip
from ..services import mockup

router = APIRouter(prefix="/api/mockups", tags=["mockups"])


@router.post("/generate")
@limiter.limit("5/hour")
async def generate_mockup(
    request: Request,
    payload: MockupRequest,
    user: dict = Depends(get_current_user),
    db: aiosqlite.Connection = Depends(get_db),
):
    try:
        result = mockup.generate(payload.business_name, payload.niche, payload.accent)
    except (ValueError, TypeError) as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Некорректные данные макета") from exc

    mockup_id = secrets.token_urlsafe(12)
    await execute(
        db,
        "INSERT INTO mockups(id, user_id, title, business_name, niche, accent, html, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            mockup_id,
            user["id"],
            result["title"],
            payload.business_name,
            payload.niche,
            payload.accent,
            result["html"],
            utcnow(),
        ),
    )
    await audit(db, user["id"], "mockup.generate", f"mockup={mockup_id}", client_ip(request))
    return {
        "id": mockup_id,
        "title": result["title"],
        "html": result["html"],
        "banner": result["banner"],
        "download": False,
        "note": "Только шаблонный демо-макет без рабочего функционала: формы не отправляются, домен и приём заявок не подключаются.",
    }


@router.get("/mine")
async def my_mockups(
    user: dict = Depends(get_current_user), db: aiosqlite.Connection = Depends(get_db)
):
    rows = await fetchall(
        db,
        "SELECT id, title, business_name, niche, created_at FROM mockups "
        "WHERE user_id = ? ORDER BY created_at DESC LIMIT 20",
        (user["id"],),
    )
    return {"mockups": [dict(r) for r in rows]}
