"""Public model pool + admin telemetry for the Polza AI balancer."""
from __future__ import annotations

from fastapi import APIRouter, Depends

from ..deps import require_admin
from ..services import call_sessions
from ..services import model_router as pool

router = APIRouter(prefix="/api/models", tags=["models"])


@router.get("")
async def models():
    """Selector payload: four models + the auto-balancing option."""
    data = pool.router.public_pool()
    data["ai_configured"] = bool(pool.settings.polza_api_key)
    return data


@router.get("/status")
async def models_status(admin: dict = Depends(require_admin)):
    """Live health of every model (latencies, circuit breakers, pool usage)."""
    data = pool.router.status()
    data["active_calls"] = call_sessions.active()
    return data
