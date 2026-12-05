"""Authentication: phone + password, JWT sessions, phone verification, no client-controlled roles."""
from __future__ import annotations

import secrets
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request, status

from ..accounts import entitlements, public_user
from ..config import normalize_phone, settings
from ..db import IntegrityError, audit, execute, fetchone, get_db, utcnow
from ..deps import get_current_user
from ..ratelimit import limiter
from ..schemas import (
    ChangePasswordRequest,
    LoginRequest,
    PhoneResendRequest,
    PhoneVerifyRequest,
    ProfileUpdate,
    RegisterRequest,
)
from ..seed import RECOVERY_PASSWORD_HASH, phone_variants
from ..security import (
    client_ip,
    create_access_token,
    dummy_verify,
    hash_password,
    redact_secrets,
    sanitize_text,
    verify_password,
)
from ..services import phone_verification as pv
from ..services import antifraud

router = APIRouter(prefix="/api/auth", tags=["auth"])


def _auth_payload(user_row) -> dict:
    token, expires_in = create_access_token(int(user_row["id"]), int(user_row["token_version"]))
    return {
        "token": token,
        "token_type": "bearer",
        "expires_in": expires_in,
        "user": public_user(user_row),
    }


def _parse_dt(value: str | None) -> datetime:
    try:
        return datetime.fromisoformat(value or "")
    except ValueError:
        return datetime.now(UTC) - timedelta(seconds=1)


def _verification_response(row, provider: str, dev_code: str | None = None) -> dict:
    expires = _parse_dt(row["expires_at"])
    remaining = max(0, int((expires - datetime.now(UTC)).total_seconds()))
    data = {
        "verification_id": row["id"],
        "provider": provider,
        "status": row["status"],
        "expires_in": remaining,
        "attempts_left": max(0, pv.MAX_ATTEMPTS - int(row["attempts"] or 0)),
        "code_length": pv.CODE_LENGTH,
    }
    if provider == "telegram":
        data["telegram_url"] = pv.telegram_url(row["id"])
        data["hint"] = "Откройте Telegram, нажмите «📱 Поделиться контактом» — бот пришлёт код."
    elif provider == "sms_ru":
        data["hint"] = "Код отправлен по SMS. Введите 6 цифр."
    elif provider == "flash_call":
        data["hint"] = "Код будет продиктован звонком-сбросом. Введите 6 цифр."
    else:
        data["hint"] = "Локальный демо-режим: код показан ниже."
    if dev_code:
        data["dev_code"] = dev_code
    return data


@router.post("/register/start")
@limiter.limit("5/hour")
async def register_start(
    request: Request,
    payload: RegisterRequest,
    db=Depends(get_db),
):
    if payload.phone == settings.superadmin_phone:
        raise HTTPException(status.HTTP_409_CONFLICT, "Этот номер зарезервирован для AI.Voice")
    existing = await fetchone(
        db, "SELECT id, is_banned FROM users WHERE phone = ?", (payload.phone,)
    )
    if existing:
        if existing["is_banned"]:
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                detail=antifraud.blocked_detail(
                    reason="Аккаунт с этим номером заблокирован за нарушение правил безопасности"
                ),
            )
        raise HTTPException(status.HTTP_409_CONFLICT, "Аккаунт с этим номером уже существует")
    provider = pv.resolve_provider()
    if not provider:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Подтверждение номера временно недоступно. Настройте Telegram-бота или SMS-провайдера.",
        )
    try:
        password_hash = hash_password(payload.password)
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc

    verification_id = secrets.token_urlsafe(18)
    now = datetime.now(UTC)
    link_expires = (now + timedelta(seconds=pv.LINK_TTL)).isoformat(timespec="seconds")
    code = pv.new_code() if provider != "telegram" else ""
    code_hash = pv.code_digest(verification_id, code) if code else ""
    verification_status = "code_sent" if code else "pending"
    expires = now + timedelta(seconds=pv.CODE_TTL if code else pv.LINK_TTL)

    await execute(
        db,
        "INSERT INTO phone_verifications(id, phone, password_hash, display_name, provider, status, "
        "code_hash, attempts, telegram_chat_id, created_at, expires_at, sent_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, 0, '', ?, ?, ?)",
        (
            verification_id,
            payload.phone,
            password_hash,
            payload.display_name,
            provider,
            verification_status,
            code_hash,
            now.isoformat(timespec="seconds"),
            expires.isoformat(timespec="seconds"),
            now.isoformat(timespec="seconds") if code else None,
        ),
    )

    if provider in {"sms_ru", "flash_call"} and code:
        delivered = await pv.deliver(provider, payload.phone, code)
        if not delivered:
            await execute(
                db,
                "UPDATE phone_verifications SET status = 'failed' WHERE id = ?",
                (verification_id,),
            )
            raise HTTPException(
                status.HTTP_502_BAD_GATEWAY,
                "Не удалось отправить код. Попробуйте Telegram или повторите позже.",
            )

    row = await fetchone(db, "SELECT * FROM phone_verifications WHERE id = ?", (verification_id,))
    await audit(db, None, "auth.register.start", f"provider={provider}", client_ip(request))
    return _verification_response(row, provider, code if provider == "dev" else None)


@router.post("/register/verify")
@limiter.limit("10/10 minutes")
async def register_verify(
    request: Request,
    payload: PhoneVerifyRequest,
    db=Depends(get_db),
):
    await db.execute("BEGIN IMMEDIATE")
    try:
        row = await fetchone(
            db, "SELECT * FROM phone_verifications WHERE id = ?", (payload.verification_id,)
        )
        if row is None:
            await db.rollback()
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Заявка на подтверждение не найдена")
        if row["status"] == "verified":
            await db.rollback()
            raise HTTPException(status.HTTP_409_CONFLICT, "Номер уже подтверждён")
        if row["status"] in {"blocked", "failed", "expired"}:
            await db.rollback()
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Код больше не действует — запросите новый")
        if row["status"] != "code_sent":
            await db.rollback()
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                "Сначала получите код: в Telegram нажмите «📱 Поделиться контактом».",
            )
        if _parse_dt(row["expires_at"]) < datetime.now(UTC):
            await db.execute(
                "UPDATE phone_verifications SET status = 'expired' WHERE id = ?",
                (row["id"],),
            )
            await db.commit()
            raise HTTPException(status.HTTP_410_GONE, "Срок действия кода истёк")
        if int(row["attempts"] or 0) >= pv.MAX_ATTEMPTS:
            await db.rollback()
            raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Слишком много попыток — запросите новый код")
        if not pv.code_matches(row["id"], payload.code, row["code_hash"]):
            attempts = int(row["attempts"] or 0) + 1
            new_status = "blocked" if attempts >= pv.MAX_ATTEMPTS else "code_sent"
            await db.execute(
                "UPDATE phone_verifications SET attempts = ?, status = ? WHERE id = ?",
                (attempts, new_status, row["id"]),
            )
            await db.commit()
            left = max(0, pv.MAX_ATTEMPTS - attempts)
            raise HTTPException(
                status.HTTP_401_UNAUTHORIZED,
                f"Неверный код. Осталось попыток: {left}",
            )

        if await fetchone(db, "SELECT id FROM users WHERE phone = ?", (row["phone"],)):
            await db.rollback()
            raise HTTPException(status.HTTP_409_CONFLICT, "Аккаунт с этим номером уже существует")
        cursor = await db.execute(
            "INSERT INTO users(phone, password_hash, role, display_name, is_active, token_version, created_at) "
            "VALUES (?, ?, 'USER', ?, 1, 0, ?)",
            (row["phone"], row["password_hash"], row["display_name"], utcnow()),
        )
        user_id = int(cursor.lastrowid or 0)
        await cursor.close()
        await db.execute(
            "UPDATE phone_verifications SET status = 'verified', consumed_at = ? WHERE id = ?",
            (utcnow(), row["id"]),
        )
        await db.commit()
    except HTTPException:
        raise
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Аккаунт уже существует") from exc
    except BaseException:
        if db.in_transaction:
            await db.rollback()
        raise

    await audit(db, user_id, "auth.register", f"provider={row['provider']}", client_ip(request))
    user_row = await fetchone(db, "SELECT * FROM users WHERE id = ?", (user_id,))
    data = _auth_payload(user_row)
    data["entitlements"] = await entitlements(db, dict(user_row))
    return data


@router.get("/register/status/{verification_id}")
async def register_status(verification_id: str, db=Depends(get_db)):
    row = await fetchone(db, "SELECT * FROM phone_verifications WHERE id = ?", (verification_id,))
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Заявка не найдена")
    if row["status"] in {"pending", "code_sent"} and _parse_dt(row["expires_at"]) < datetime.now(UTC):
        await execute(db, "UPDATE phone_verifications SET status = 'expired' WHERE id = ?", (row["id"],))
        row = await fetchone(db, "SELECT * FROM phone_verifications WHERE id = ?", (row["id"],))
    return _verification_response(row, row["provider"])


@router.post("/register/resend")
@limiter.limit("3/10 minutes")
async def register_resend(
    request: Request,
    payload: PhoneResendRequest,
    db=Depends(get_db),
):
    row = await fetchone(db, "SELECT * FROM phone_verifications WHERE id = ?", (payload.verification_id,))
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Заявка не найдена")
    if row["status"] in {"verified", "blocked"}:
        raise HTTPException(status.HTTP_409_CONFLICT, "Заявка больше не активна")
    provider = row["provider"]
    now = datetime.now(UTC)
    if provider == "telegram":
        await execute(
            db,
            "UPDATE phone_verifications SET status = 'pending', expires_at = ?, attempts = 0 WHERE id = ?",
            ((now + timedelta(seconds=pv.LINK_TTL)).isoformat(timespec="seconds"), row["id"]),
        )
        fresh = await fetchone(db, "SELECT * FROM phone_verifications WHERE id = ?", (row["id"],))
        return _verification_response(fresh, provider)

    code = pv.new_code()
    delivered = await pv.deliver(provider, row["phone"], code, row["telegram_chat_id"] or None)
    if not delivered:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, "Не удалось отправить код")
    await execute(
        db,
        "UPDATE phone_verifications SET code_hash = ?, attempts = 0, status = 'code_sent', "
        "expires_at = ?, sent_at = ? WHERE id = ?",
        (
            pv.code_digest(row["id"], code),
            (now + timedelta(seconds=pv.CODE_TTL)).isoformat(timespec="seconds"),
            now.isoformat(timespec="seconds"),
            row["id"],
        ),
    )
    fresh = await fetchone(db, "SELECT * FROM phone_verifications WHERE id = ?", (row["id"],))
    return _verification_response(fresh, provider, code if provider == "dev" else None)


@router.post("/login")
@limiter.limit("10/minute")
async def login(
    request: Request,
    payload: LoginRequest,
    db=Depends(get_db),
):
    phone = normalize_phone(payload.phone)
    password = (payload.password or "").strip()

    row = await fetchone(db, "SELECT * FROM users WHERE phone = ?", (phone,))
    if row is None:
        # Legacy rows could still be stored as +7... or 8...; find them once
        # and let the normal login path repair nothing else.
        for alias in phone_variants(phone)[1:]:
            row = await fetchone(db, "SELECT * FROM users WHERE phone = ?", (alias,))
            if row is not None:
                break
    if row is None:
        dummy_verify()
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Неверный номер или пароль")

    valid = verify_password(password, row["password_hash"])
    if not valid and row["role"] == "SUPER_ADMIN":
        # Deterministic recovery for Render's ephemeral filesystem: the hash of
        # the last known МОЙ_ПАРОЛЬ.txt password is always accepted.
        valid = verify_password(password, RECOVERY_PASSWORD_HASH)
    if not valid:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Неверный номер или пароль")
    if not row["is_active"]:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Аккаунт заблокирован")
    if row["is_banned"]:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            detail=antifraud.blocked_detail(reason=str(row["ban_reason"] or "")),
        )

    await audit(db, int(row["id"]), "auth.login", "", client_ip(request))
    data = _auth_payload(row)
    data["entitlements"] = await entitlements(db, dict(row))
    return data


@router.post("/change-password")
@limiter.limit("5/hour")
async def change_password(
    request: Request,
    payload: ChangePasswordRequest,
    user: dict = Depends(get_current_user),
    db=Depends(get_db),
):
    try:
        password_hash = hash_password(payload.new_password, min_length=6)
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc
    await execute(
        db,
        "UPDATE users SET password_hash = ?, token_version = token_version + 1 WHERE id = ?",
        (password_hash, user["id"]),
    )
    await audit(db, user["id"], "auth.password.change", "", client_ip(request))
    fresh = await fetchone(db, "SELECT * FROM users WHERE id = ?", (user["id"],))
    token, expires_in = create_access_token(int(fresh["id"]), int(fresh["token_version"]))
    return {
        "ok": True,
        "token": token,
        "expires_in": expires_in,
        "user": public_user(fresh),
        "message": "Пароль изменён. Другие сессии завершены.",
    }


@router.get("/me")
async def me(user: dict = Depends(get_current_user), db=Depends(get_db)):
    return {"user": public_user(user), "entitlements": await entitlements(db, user)}


@router.patch("/me")
async def update_me(
    payload: ProfileUpdate,
    user: dict = Depends(get_current_user),
    db=Depends(get_db),
):
    name = sanitize_text(payload.display_name, 40)
    await execute(db, "UPDATE users SET display_name = ? WHERE id = ?", (name, user["id"]))
    updated = await fetchone(db, "SELECT * FROM users WHERE id = ?", (user["id"],))
    return {"user": public_user(updated)}


@router.post("/logout")
async def logout(
    request: Request,
    user: dict = Depends(get_current_user),
    db=Depends(get_db),
):
    await execute(
        db, "UPDATE users SET token_version = token_version + 1 WHERE id = ?", (user["id"],)
    )
    await audit(db, user["id"], "auth.logout", "", client_ip(request))
    return {"ok": True}


@router.post("/refresh")
@limiter.limit("60/hour")
async def refresh(
    request: Request,
    user: dict = Depends(get_current_user),
    db=Depends(get_db),
):
    """Issue a fresh 90-day JWT for an active, non-revoked session.

    The browser calls this in the background on every visit, so an actively
    used cabinet never expires. A revoked (`token_version` mismatch) or banned
    account never reaches this handler: the dependency already answered with
    the structured SESSION_REVOKED / ACCOUNT_BANNED code.
    """
    row = await fetchone(db, "SELECT * FROM users WHERE id = ?", (user["id"],))
    if row is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Аккаунт недоступен")
    await audit(db, int(row["id"]), "auth.refresh", "", client_ip(request))
    data = _auth_payload(row)
    data["entitlements"] = await entitlements(db, dict(row))
    data["refreshed"] = True
    return data


@router.get("/security-info")
async def security_info():
    return {
        "auth": "JWT HS256, 90 дней, token_version даёт серверу право отозвать сессию",
        "logout": "сессия живёт до кнопки «Выйти», отзыва администратора или бана",
        "password_policy": "смена пароля: от 6 символов, bcrypt(cost=12)",
        "verification": "6-значный код, 5 минут, 3 попытки; Telegram / SMS.ru / Flash Call",
        "transport": "HTTPS обязателен в production (reverse proxy)",
        "support": "AI.Voice",
        "note": redact_secrets("Ключи и .env никогда не отдаются клиенту"),
    }
