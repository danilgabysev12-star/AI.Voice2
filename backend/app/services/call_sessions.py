"""Per-call isolated async contexts.

Each conversation gets its own lock and its own message window: turns of one
call are serialised (so two browser tabs cannot interleave memory), while
different calls run fully in parallel and never touch each other's history.
The message text itself stays in SQLite — this registry only holds cheap
synchronisation primitives, so it scales to thousands of live calls.

Every registry operation is guarded: a failure on one line must never break
the other four, and a slot is always returned to the pool.
"""
from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field

log = logging.getLogger("aivoice.sessions")


@dataclass
class CallSession:
    call_id: int
    user_id: int
    model: str
    created_at: float = field(default_factory=time.time)
    last_turn_at: float = field(default_factory=time.time)
    turns: int = 0
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    # Set when the turn ends with a human-handoff; a slot in this state is
    # still released normally but the status is reported to the UI.
    needs_human: bool = False


_sessions: dict[int, CallSession] = {}
_registry_lock = asyncio.Lock()
MAX_TRACKED = 5000
STALE_SECONDS = 2 * 60 * 60
REGISTRY_TIMEOUT = 5.0


def _purge_stale_locked() -> None:
    """Drop sessions that were abandoned (crashed tab) — never while locked."""
    cutoff = time.time() - STALE_SECONDS
    for call_id, session in list(_sessions.items()):
        if session.last_turn_at < cutoff and not session.lock.locked():
            _sessions.pop(call_id, None)


async def acquire(call_id: int, user_id: int, model: str) -> CallSession:
    """Get or create the isolated session object for a call.

    Registry lock is taken with a timeout and all bookkeeping is guarded, so a
    broken line can only fail its own request — never the whole multi-line run.
    """
    try:
        await asyncio.wait_for(_registry_lock.acquire(), timeout=REGISTRY_TIMEOUT)
    except (asyncio.TimeoutError, RuntimeError) as exc:  # pragma: no cover - overload only
        log.warning("session registry busy for call=%s: %s", call_id, type(exc).__name__)
        # Degrade gracefully: a private session still keeps this call isolated.
        return CallSession(call_id=call_id, user_id=user_id, model=model)
    try:
        _purge_stale_locked()
        session = _sessions.get(call_id)
        if session is None:
            if len(_sessions) >= MAX_TRACKED:
                oldest = min(_sessions.values(), key=lambda item: item.last_turn_at)
                _sessions.pop(oldest.call_id, None)
            session = CallSession(call_id=call_id, user_id=user_id, model=model)
            _sessions[call_id] = session
        session.last_turn_at = time.time()
        return session
    except Exception as exc:  # noqa: BLE001 - registry must never kill the call
        log.warning("session acquire failed call=%s: %s", call_id, type(exc).__name__)
        return CallSession(call_id=call_id, user_id=user_id, model=model)
    finally:
        _registry_lock.release()


async def release(call_id: int) -> None:
    """Idempotent, exception-free slot release."""
    try:
        await asyncio.wait_for(_registry_lock.acquire(), timeout=REGISTRY_TIMEOUT)
    except (asyncio.TimeoutError, RuntimeError):
        return
    try:
        _sessions.pop(call_id, None)
    except Exception as exc:  # noqa: BLE001
        log.warning("session release failed call=%s: %s", call_id, type(exc).__name__)
    finally:
        _registry_lock.release()


def release_nowait(call_id: int) -> None:
    """Best-effort synchronous release used from exception paths."""
    try:
        _sessions.pop(call_id, None)
    except Exception:  # noqa: BLE001
        pass


def active() -> int:
    try:
        return len(_sessions)
    except Exception:  # noqa: BLE001
        return 0


def stats() -> dict[str, int]:
    try:
        return {
            "tracked": len(_sessions),
            "max_tracked": MAX_TRACKED,
            "stale_after_sec": STALE_SECONDS,
            "needs_human": sum(1 for item in _sessions.values() if item.needs_human),
        }
    except Exception:  # noqa: BLE001
        return {"tracked": 0, "max_tracked": MAX_TRACKED, "stale_after_sec": STALE_SECONDS, "needs_human": 0}
