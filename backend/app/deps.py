"""Shared FastAPI dependencies."""
from __future__ import annotations

import aiosqlite
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from .db import get_db
from .security import AuthError, decode_access_token, fingerprint_hash
from .services import antifraud

bearer_scheme = HTTPBearer(auto_error=False, scheme_name="BearerAuth")

USER_COLUMNS = (
    "id, phone, role, display_name, is_active, is_banned, ban_reason, "
    "token_version, created_at"
)


def _auth_error(code: str, message: str, status_code: int = status.HTTP_401_UNAUTHORIZED):
    """Structured auth failure the web client can classify without guessing.

    Only `SESSION_REVOKED` and `ACCOUNT_BANNED` may ever wipe the browser
    session; every other code (a Render cold start, an expired token, a bad
    header) keeps the stored JWT and the saved cabinet intact.
    """
    return HTTPException(status_code, detail={"code": code, "message": message})


async def _load_user(db, user_id: int) -> dict | None:
    row = await (await db.execute(
        f"SELECT {USER_COLUMNS} FROM users WHERE id = ?",
        (user_id,),
    )).fetchone()
    return dict(row) if row is not None else None


async def get_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: aiosqlite.Connection = Depends(get_db),
) -> dict:
    if credentials is None or not credentials.credentials:
        raise _auth_error("AUTH_REQUIRED", "Требуется авторизация")
    try:
        payload = decode_access_token(credentials.credentials)
    except AuthError as exc:
        raise _auth_error("TOKEN_INVALID", str(exc)) from exc

    try:
        user_id = int(payload["sub"])
    except (KeyError, TypeError, ValueError) as exc:
        raise _auth_error("TOKEN_INVALID", "Некорректный токен") from exc

    row = await _load_user(db, user_id)
    if row is None:
        raise _auth_error("ACCOUNT_NOT_FOUND", "Аккаунт недоступен")
    if not row["is_active"]:
        raise _auth_error("ACCOUNT_DISABLED", "Аккаунт заблокирован")
    # A banned account loses access to every protected endpoint at once.
    antifraud.assert_not_banned(row)
    # Role is ALWAYS taken from the database, never from the token. A version
    # mismatch means the administrator (or the owner's «Выйти») revoked it.
    if int(payload.get("tv", -1)) != int(row["token_version"]):
        raise _auth_error("SESSION_REVOKED", "Сессия отозвана, войдите снова")
    return row


async def get_optional_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: aiosqlite.Connection = Depends(get_db),
) -> dict | None:
    """Anonymous-friendly variant for public endpoints that may ban on abuse."""
    if credentials is None or not credentials.credentials:
        return None
    try:
        payload = decode_access_token(credentials.credentials)
        user_id = int(payload["sub"])
    except (AuthError, KeyError, TypeError, ValueError):
        return None
    row = await _load_user(db, user_id)
    if row is None or not row["is_active"]:
        return None
    antifraud.assert_not_banned(row)
    if int(payload.get("tv", -1)) != int(row["token_version"]):
        return None
    return row


async def require_admin(user: dict = Depends(get_current_user)) -> dict:
    if user["role"] != "SUPER_ADMIN":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Недостаточно прав")
    return user


def require_device(x_device_id: str | None) -> str:
    if not x_device_id:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Не передан идентификатор устройства")
    try:
        return fingerprint_hash(x_device_id)
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
