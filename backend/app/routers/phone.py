"""Instant phone bridge: /api/phone/*.

The second smartphone opens ``/phone`` (usually from the QR code in the
cabinet), unlocks audio and starts polling.  As soon as the operator presses
«Начать обзвон» the server flips the normalized number to ``ringing`` and the
phone shows the incoming-call screen.  Answering turns the slot into
``talking``: the phone speaks the opening line with the studio voice, listens
with SpeechRecognition and posts every recognized phrase here.  This router
runs the same agent brain as the desktop line and mirrors the subtitles back to
the laptop through the transcript in ``GET /api/phone/poll``.

The slot itself is memory-only (see ``services.phone_bridge``): no PII is
written to disk and a ring disappears on its own after two minutes.
"""
from __future__ import annotations

import asyncio
import logging
import time

import aiosqlite
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status

from ..catalog import CALL_SYSTEM_PROMPT, FALLBACK_MARKER, FALLBACK_LINE_EN, FALLBACK_LINE_RU
from ..config import settings
from ..db import get_db
from ..deps import get_current_user, get_optional_user
from ..ratelimit import limiter
from ..schemas import PhoneNumberRequest, PhoneRingRequest, PhoneTranscriptRequest
from ..security import client_ip, redact_secrets, sanitize_text
from ..services import antifraud, phone_bridge, translate
from ..services.model_router import router as model_router
from ..services.polza import voice_fallback

log = logging.getLogger("aivoice.phone-api")
router = APIRouter(prefix="/api/phone", tags=["phone"])

TURN_TIMEOUT = 40
MAX_TURNS_PER_CALL = 200


def _fallback_line(lang: str) -> str:
    return FALLBACK_LINE_EN if str(lang or "ru").startswith("en") else FALLBACK_LINE_RU


def _default_prompt(lang: str, knowledge: str = "") -> str:
    """Same prompt the desktop line uses, imported lazily to avoid a cycle."""
    from .voice import _system_prompt

    return _system_prompt(CALL_SYSTEM_PROMPT, knowledge, lang)


@router.post("/ring")
@limiter.limit("60/minute")
async def ring_phone(
    request: Request,
    payload: PhoneRingRequest,
    user: dict = Depends(get_current_user),
    db: aiosqlite.Connection = Depends(get_db),
):
    """Put the number into ``ringing`` and hand the call payload to the phone."""
    knowledge = ""
    try:
        from ..db import get_setting

        knowledge = (await get_setting(db, f"knowledge:{user['id']}", "")).strip()[:4000]
    except Exception as exc:  # noqa: BLE001 - a missing knowledge base must not block a ring
        log.warning("phone ring knowledge load failed: %s", type(exc).__name__)
    slot = phone_bridge.ring(
        payload.number,
        lang=payload.lang,
        voice=payload.voice or "",
        opening=payload.opening or "",
        system_prompt=payload.system_prompt or _default_prompt(payload.lang, knowledge),
        call_id=payload.call_id,
        user_id=user["id"],
    )
    return {
        "ok": True,
        "number": slot["number"],
        "status": slot["status"],
        "ring_id": slot["ring_id"],
        "listening": slot["listening"],
        "hint": "Телефон подключён — звонок уже звонит."
        if slot["listening"]
        else "Телефон ещё не открыл /phone: отправьте ему QR-код из кабинета.",
    }


@router.get("/poll")
@limiter.limit("900/minute")
async def poll_phone(
    request: Request,
    number: str = Query(min_length=10, max_length=20),
):
    """Phone heartbeat: current status + ring payload + live subtitles."""
    try:
        normalized = phone_bridge.normalize(number)
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
    slot = phone_bridge.poll(normalized)
    return {"ok": True, "server_time": time.time(), **slot}


@router.post("/answer")
@limiter.limit("60/minute")
async def answer_phone(request: Request, payload: PhoneNumberRequest):
    """The green button: the phone is on the line and may talk."""
    try:
        slot = phone_bridge.answer(payload.number)
    except ValueError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    return {"ok": True, **slot}


@router.post("/hangup")
@limiter.limit("120/minute")
async def hangup_phone(request: Request, payload: PhoneNumberRequest):
    """Red button or a closed tab: stop the ring and mute the line."""
    slot = phone_bridge.hangup(payload.number, reason=client_ip(request))
    return {"ok": True, **slot}


@router.get("/transcript")
async def phone_transcript(
    request: Request,
    number: str = Query(min_length=10, max_length=20),
    user: dict = Depends(get_current_user),
):
    """Subtitles for the laptop: the same lines the phone just showed."""
    try:
        slot = phone_bridge.snapshot(number)
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
    if slot is None:
        return {"ok": True, "number": phone_bridge.normalize(number), "status": "idle", "seq": 0, "transcript": []}
    return {
        "ok": True,
        "number": slot["number"],
        "status": slot["status"],
        "call_id": slot["call_id"],
        "seq": slot["seq"],
        "listening": slot["listening"],
        "transcript": slot["transcript"],
    }


@router.post("/transcript")
@limiter.limit("40/minute;600/hour")
async def phone_turn(
    request: Request,
    payload: PhoneTranscriptRequest,
    user: dict | None = Depends(get_optional_user),
    db: aiosqlite.Connection = Depends(get_db),
):
    """One spoken turn from the phone: AI answer + subtitle mirroring.

    The phone posts the recognized phrase; the server runs the exact same agent
    brain as the desktop console and returns the reply that the phone voices
    through /api/voice/tts.
    """
    slot = phone_bridge.snapshot(payload.number)
    if slot is None or slot["status"] != phone_bridge.STATUS_TALKING:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Разговор уже завершён. Нажмите «Включить приём звонков», чтобы принять новый.",
        )
    if slot["turns"] >= MAX_TURNS_PER_CALL * 2:
        phone_bridge.hangup(payload.number, reason="turn limit")
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Лимит реплик на этот звонок исчерпан")

    lang = payload.lang or slot["lang"] or "ru"
    await antifraud.guard(db, user, (payload.text,), ip=client_ip(request), action="phone.turn")

    phone_bridge.add_turn(payload.number, "user", payload.text)
    system_prompt = phone_bridge.system_prompt(payload.number) or _default_prompt(lang)
    messages: list[dict[str, str]] = [{"role": "system", "content": system_prompt}]
    for item in phone_bridge.history(payload.number, limit=16):
        role = item.get("role")
        text = item.get("text")
        if role in {"user", "assistant"} and isinstance(text, str):
            messages.append({"role": role, "content": text[:1500]})

    completion = None
    try:
        completion = await asyncio.wait_for(
            model_router.complete(
                messages,
                model=settings.polza_model,
                temperature=0.6,
                max_tokens=450,
                reasoning="off",
            ),
            timeout=TURN_TIMEOUT,
        )
    except (asyncio.TimeoutError, Exception) as exc:  # noqa: BLE001 - never drop the line
        log.warning("phone turn LLM failed: %s", type(exc).__name__)
        completion = None

    if completion is None:
        reply = voice_fallback(payload.text)
        source = "offline"
        model_label = "offline"
    else:
        reply = completion.text
        source = "ai"
        model_label = completion.model_label

    reply = redact_secrets(sanitize_text(reply, 1200))
    await antifraud.guard(db, user, (reply,), ip=client_ip(request), action="phone.answer")
    if str(lang).startswith("en") and translate.has_cyrillic(reply):
        reply = await translate.to_english(reply)
    needs_human = FALLBACK_MARKER in reply or reply.strip() == _fallback_line(lang)

    phone_bridge.add_turn(payload.number, "assistant", reply)
    return {
        "ok": True,
        "reply": reply,
        "source": source,
        "model_label": model_label,
        "lang": lang,
        "voice": slot["voice"],
        "needs_human": bool(needs_human),
        "status": phone_bridge.status(payload.number),
        "seq": (phone_bridge.snapshot(payload.number) or {}).get("seq", 0),
    }
