"""Instant bridge between the operator console and a second smartphone.

The operator presses «Начать обзвон» for a number; the phone that opened
``/phone?num=<number>`` polls ``/api/phone/poll`` for the same number and gets
``status="ringing"``.  Everything lives in memory: a ring is cheap, ephemeral
and must never survive a redeploy, so there is no database table, no migration
and no disk IO on the hot path.

Each slot is bound to the normalized 11-digit phone number, therefore two
different numbers can never see each other's call or transcript.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field

log = logging.getLogger("aivoice.phone")

RING_TTL_SEC = 120          # an unanswered ring goes silent after two minutes
TALK_TTL_SEC = 60 * 60      # a forgotten tab stops holding a slot after an hour
IDLE_TTL_SEC = 60 * 60      # evict idle numbers nobody touched for an hour
MAX_TRANSCRIPT = 80         # keep the last 40 turns of subtitles
MAX_SLOTS = 2000

STATUS_IDLE = "idle"
STATUS_RINGING = "ringing"
STATUS_TALKING = "talking"


@dataclass
class PhoneSlot:
    number: str
    status: str = STATUS_IDLE
    ring_id: int = 0
    lang: str = "ru"
    voice: str = ""
    opening: str = ""
    system_prompt: str = ""
    call_id: int | None = None
    user_id: int | None = None
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    ring_started_at: float | None = None
    answered_at: float | None = None
    ended_at: float | None = None
    last_poll_at: float | None = None
    polls: int = 0
    seq: int = 0
    transcript: list[dict] = field(default_factory=list)


_slots: dict[str, PhoneSlot] = {}
_ring_counter = 0


def normalize(number: str) -> str:
    """11 digits starting with 7, or ValueError from the shared helper."""
    from ..config import normalize_phone

    return normalize_phone(number)


def _purge() -> None:
    now = time.time()
    for key, slot in list(_slots.items()):
        if slot.status == STATUS_RINGING and slot.ring_started_at:
            if now - slot.ring_started_at > RING_TTL_SEC:
                slot.status = STATUS_IDLE
                slot.ended_at = now
                slot.updated_at = now
                log.info("phone ring expired number=***%s", key[-2:])
        idle_for = now - slot.updated_at
        if slot.status == STATUS_IDLE and idle_for > IDLE_TTL_SEC:
            _slots.pop(key, None)
        elif slot.status == STATUS_TALKING and idle_for > TALK_TTL_SEC:
            slot.status = STATUS_IDLE
            slot.ended_at = now
            slot.updated_at = now
    if len(_slots) > MAX_SLOTS:
        oldest = sorted(_slots.values(), key=lambda item: item.updated_at)[: len(_slots) - MAX_SLOTS]
        for slot in oldest:
            _slots.pop(slot.number, None)


def _slot(number: str) -> PhoneSlot:
    global _ring_counter
    key = normalize(number)
    _purge()
    slot = _slots.get(key)
    if slot is None:
        slot = PhoneSlot(number=key)
        _slots[key] = slot
    return slot


def _public(slot: PhoneSlot) -> dict:
    return {
        "number": slot.number,
        "status": slot.status,
        "ring_id": slot.ring_id,
        "lang": slot.lang,
        "voice": slot.voice,
        "opening": slot.opening,
        "call_id": slot.call_id,
        "answered": slot.answered_at is not None,
        "seq": slot.seq,
        "turns": len(slot.transcript),
        "transcript": slot.transcript[-40:],
        "ringing_for_sec": int(time.time() - slot.ring_started_at) if slot.ring_started_at and slot.status == STATUS_RINGING else 0,
        "listening": bool(slot.last_poll_at and time.time() - slot.last_poll_at < 45),
    }


def ring(
    number: str,
    *,
    lang: str = "ru",
    voice: str = "",
    opening: str = "",
    system_prompt: str = "",
    call_id: int | None = None,
    user_id: int | None = None,
    transcript_seed: list[dict] | None = None,
) -> dict:
    """Switch the number to ``ringing`` and hand the call payload to the phone."""
    global _ring_counter
    slot = _slot(number)
    _ring_counter += 1
    slot.status = STATUS_RINGING
    slot.ring_id = _ring_counter
    slot.lang = "en" if str(lang or "ru").lower().startswith("en") else "ru"
    slot.voice = str(voice or "")
    slot.opening = str(opening or "")[:400]
    slot.system_prompt = str(system_prompt or "")[:6000]
    slot.call_id = int(call_id) if call_id else None
    slot.user_id = int(user_id) if user_id else None
    slot.ring_started_at = time.time()
    slot.answered_at = None
    slot.ended_at = None
    slot.updated_at = slot.ring_started_at
    slot.transcript = list(transcript_seed or [])[-MAX_TRANSCRIPT:]
    slot.seq = len(slot.transcript)
    log.info("phone ring #%s queued for ***%s", slot.ring_id, slot.number[-2:])
    return _public(slot)


def poll(number: str) -> dict:
    """Cheap heartbeat from the phone: returns the current slot state."""
    slot = _slot(number)
    slot.last_poll_at = time.time()
    slot.polls += 1
    if slot.status != STATUS_IDLE:
        slot.updated_at = max(slot.updated_at, slot.last_poll_at)
    _purge()
    return _public(slot)


def snapshot(number: str) -> dict | None:
    key = normalize(number)
    slot = _slots.get(key)
    return _public(slot) if slot is not None else None


def answer(number: str) -> dict:
    slot = _slot(number)
    if slot.status != STATUS_RINGING:
        raise ValueError("Звонок уже не звонит: обновите страницу и включите приём заново")
    slot.status = STATUS_TALKING
    slot.answered_at = time.time()
    slot.updated_at = slot.answered_at
    if slot.opening:
        add_turn(number, "assistant", slot.opening)
    log.info("phone answered ring #%s for ***%s", slot.ring_id, slot.number[-2:])
    return _public(slot)


def hangup(number: str, *, reason: str = "") -> dict:
    slot = _slot(number)
    slot.status = STATUS_IDLE
    slot.ended_at = time.time()
    slot.updated_at = slot.ended_at
    slot.ring_started_at = None
    slot.answered_at = None
    log.info("phone hangup ***%s reason=%s", slot.number[-2:], reason[:40] or "none")
    return _public(slot)


def add_turn(number: str, role: str, text: str) -> dict:
    slot = _slot(number)
    slot.seq += 1
    item = {
        "seq": slot.seq,
        "role": "assistant" if role == "assistant" else "user",
        "text": str(text or "")[:1200],
        "at": time.time(),
    }
    slot.transcript.append(item)
    if len(slot.transcript) > MAX_TRANSCRIPT:
        slot.transcript = slot.transcript[-MAX_TRANSCRIPT:]
    slot.updated_at = time.time()
    return item


def history(number: str, limit: int = 14) -> list[dict]:
    slot = _slots.get(normalize(number))
    if slot is None:
        return []
    return slot.transcript[-limit:]


def system_prompt(number: str) -> str:
    """Private agent prompt; never exposed on the public poll endpoint."""
    slot = _slots.get(normalize(number))
    return slot.system_prompt if slot is not None else ""


def status(number: str) -> str:
    slot = _slots.get(normalize(number))
    return slot.status if slot is not None else STATUS_IDLE


def stats() -> dict:
    _purge()
    return {
        "slots": len(_slots),
        "ringing": sum(1 for item in _slots.values() if item.status == STATUS_RINGING),
        "talking": sum(1 for item in _slots.values() if item.status == STATUS_TALKING),
        "max_slots": MAX_SLOTS,
        "ring_ttl_sec": RING_TTL_SEC,
    }


def reset_all() -> None:
    """Test helper: drop every slot (never called from product code)."""
    _slots.clear()
