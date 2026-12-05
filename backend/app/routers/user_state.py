"""Cloud persistence of the operator's cabinet state.

``GET/POST /api/user/state`` store one JSON document per user in
``users.settings_json`` (PostgreSQL/Neon in production, SQLite locally). The
document holds the call templates, custom prompt, selected voice, interface
language and phone-number list, so the Windows app and the web cabinet restore
the exact same working setup after a reinstall or a new device login.

The local ``localStorage`` remains the primary, offline-first copy: the server
is only a backup and a cross-device sync. A failed request (Render 502/503,
timeout, offline) never invalidates the token and never loses the draft.
"""
from __future__ import annotations

import json
import logging

import aiosqlite
from fastapi import APIRouter, Depends, HTTPException, Request, status

from ..db import execute, fetchone, get_db, utcnow
from ..deps import get_current_user
from ..ratelimit import limiter
from ..schemas import UserStateUpdate

log = logging.getLogger("aivoice.user-state")
router = APIRouter(prefix="/api/user", tags=["user"])

# A full draft with prompts and phone lists is tiny; 128 KB is a hard ceiling.
MAX_STATE_BYTES = 128 * 1024
MAX_DEPTH = 6


def _validate_state(value) -> dict:
    """Accept only a bounded, JSON-serialisable object tree."""
    if not isinstance(value, dict):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "state должен быть объектом")
    try:
        encoded = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError) as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "state не сериализуется в JSON") from exc
    if len(encoded.encode("utf-8")) > MAX_STATE_BYTES:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, "state слишком большой")
    stack = [(value, 0)]
    while stack:
        node, depth = stack.pop()
        if depth > MAX_DEPTH:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "state слишком вложенный")
        if isinstance(node, dict):
            if len(node) > 200:
                raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "слишком много полей")
            stack.extend((child, depth + 1) for child in node.values())
        elif isinstance(node, list):
            if len(node) > 500:
                raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "слишком длинный список")
            stack.extend((child, depth + 1) for child in node)
        elif not isinstance(node, (str, int, float, bool, type(None))):
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "недопустимый тип в state")
    return value


def _load_state(raw: str | None) -> dict:
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


@router.get("/state")
async def get_user_state(
    user: dict = Depends(get_current_user),
    db: aiosqlite.Connection = Depends(get_db),
):
    """Return the saved cabinet state; an empty object for a new account."""
    row = await fetchone(db, "SELECT settings_json FROM users WHERE id = ?", (user["id"],))
    return {"state": _load_state(row["settings_json"] if row else ""), "synced": True}


@router.post("/state")
@limiter.limit("120/minute")
async def save_user_state(
    request: Request,
    payload: UserStateUpdate,
    user: dict = Depends(get_current_user),
    db: aiosqlite.Connection = Depends(get_db),
):
    """Upsert the whole cabinet state. Never touches the session or the token."""
    state_value = _validate_state(payload.state)
    encoded = json.dumps(state_value, ensure_ascii=False, separators=(",", ":"))
    await execute(
        db,
        "UPDATE users SET settings_json = ? WHERE id = ?",
        (encoded, user["id"]),
    )
    log.info("user state saved user=%s bytes=%s", user["id"], len(encoded.encode("utf-8")))
    return {
        "ok": True,
        "synced": True,
        "updated_at": utcnow(),
        "client_updated_at": payload.client_updated_at,
        "bytes": len(encoded.encode("utf-8")),
    }
