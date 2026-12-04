"""24/7 AI support widget backend (public, rate-limited, secret-redacting)."""
from __future__ import annotations

import logging
import secrets

import aiosqlite
from fastapi import APIRouter, Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from ..db import execute, fetchall, get_db, get_setting, utcnow
from ..ratelimit import limiter
from ..schemas import SupportRequest
from ..security import AuthError, decode_access_token, redact_secrets, sanitize_text
from ..services.polza import chat, support_fallback

log = logging.getLogger("dvoice.support")
router = APIRouter(prefix="/api/support", tags=["support"])
optional_bearer = HTTPBearer(auto_error=False)


async def optional_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(optional_bearer),
    db: aiosqlite.Connection = Depends(get_db),
) -> dict | None:
    if credentials is None or not credentials.credentials:
        return None
    try:
        payload = decode_access_token(credentials.credentials)
        user_id = int(payload["sub"])
    except (AuthError, KeyError, TypeError, ValueError):
        return None
    cursor = await db.execute(
        "SELECT id, phone, role, display_name, is_active, token_version, created_at "
        "FROM users WHERE id = ?",
        (user_id,),
    )
    row = await cursor.fetchone()
    await cursor.close()
    if row is None or not row["is_active"] or int(payload.get("tv", -1)) != int(row["token_version"]):
        return None
    return dict(row)


@router.post("")
@limiter.limit("12/minute;60/hour")
async def support_chat(
    request: Request,
    payload: SupportRequest,
    user: dict | None = Depends(optional_user),
    db: aiosqlite.Connection = Depends(get_db),
):
    session_id = payload.session_id or f"s_{secrets.token_urlsafe(16)}"
    history_rows = await fetchall(
        db,
        "SELECT role, content FROM support_messages WHERE session_id = ? ORDER BY id DESC LIMIT 8",
        (session_id,),
    )
    history = [{"role": r["role"], "content": r["content"][:900]} for r in reversed(history_rows)]
    system_prompt = await get_setting(db, "support_prompt")

    messages = [{"role": "system", "content": system_prompt}]
    messages.extend(history)
    messages.append({"role": "user", "content": payload.message})

    answer = await chat(messages, temperature=0.5, max_tokens=320)
    source = "ai"
    if not answer:
        answer = support_fallback(payload.message)
        source = "offline"
    answer = redact_secrets(sanitize_text(answer, 1600))

    await execute(
        db,
        "INSERT INTO support_messages(session_id, user_id, role, content, source, created_at) "
        "VALUES (?, ?, 'user', ?, 'user', ?)",
        (session_id, user["id"] if user else None, payload.message[:2000], utcnow()),
    )
    await execute(
        db,
        "INSERT INTO support_messages(session_id, user_id, role, content, source, created_at) "
        "VALUES (?, ?, 'assistant', ?, ?, ?)",
        (session_id, user["id"] if user else None, answer, source, utcnow()),
    )
    log.info("support reply session=%s user=%s source=%s", session_id[:12], bool(user), source)
    return {"reply": answer, "source": source, "session_id": session_id}
