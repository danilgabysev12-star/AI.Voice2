"""SIP integration boundary.

The product ships with a safe, explicit adapter instead of pretending a carrier
is connected. Configure a real SIP gateway / provider in `sip_config.json`
(or with SIP_* environment variables) to enable outbound calls.
"""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any

import httpx

from ..config import settings

log = logging.getLogger("dvoice.sip")


class SipNotConfigured(Exception):
    pass


class SipError(Exception):
    pass


def _read_config() -> dict[str, Any]:
    path: Path = settings.sip_config_path
    data: dict[str, Any] = {}
    try:
        if path.exists():
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                data = raw
    except (OSError, ValueError):
        log.warning("sip_config.json is unreadable; SIP stays disabled")
        data = {}
    # Environment overrides keep credentials out of the repository.
    if os.getenv("SIP_ENABLED"):
        data["enabled"] = os.getenv("SIP_ENABLED", "").lower() in {"1", "true", "yes"}
    if os.getenv("SIP_GATEWAY_URL"):
        data["gateway_url"] = os.getenv("SIP_GATEWAY_URL", "").strip()
    if os.getenv("SIP_CALLER_ID"):
        data["caller_id"] = os.getenv("SIP_CALLER_ID", "").strip()
    return data


def status() -> dict[str, Any]:
    """Public status: never returns passwords, tokens or gateway secrets."""
    cfg = _read_config()
    gateway = str(cfg.get("gateway_url") or "").strip()
    enabled = bool(cfg.get("enabled")) and gateway.startswith(("https://", "http://"))
    reason = ""
    if not cfg.get("enabled"):
        reason = "SIP выключен в sip_config.json"
    elif not gateway:
        reason = "Не задан gateway_url SIP-провайдера"
    return {
        "configured": enabled,
        "provider": str(cfg.get("provider") or "")[:40],
        "caller_id": str(cfg.get("caller_id") or "")[:24],
        "transport": str(cfg.get("transport") or "tls")[:8],
        "reason": reason,
    }


async def place_call(to_number: str, call_id: int) -> dict[str, Any]:
    """Ask the configured provider gateway to start an outbound call.

    Expected gateway contract: POST {gateway_url}/calls
      { "to": "+7...", "caller_id": "...", "metadata": {"call_id": 123} }
    returning {"provider_call_id": "...", "status": "queued"}.
    """
    cfg = _read_config()
    info = status()
    if not info["configured"]:
        raise SipNotConfigured(info["reason"] or "SIP-провайдер не настроен")
    gateway = str(cfg["gateway_url"]).rstrip("/")
    token = os.getenv(str(cfg.get("api_key_env") or "SIP_GATEWAY_KEY"), "").strip()
    if not token:
        raise SipNotConfigured("Не задан ключ SIP-шлюза (SIP_GATEWAY_KEY)")
    payload = {
        "to": to_number,
        "caller_id": info["caller_id"],
        "metadata": {"call_id": call_id, "product": "AI.Voice"},
    }
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            resp = await client.post(
                f"{gateway}/calls",
                json=payload,
                headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
            )
    except httpx.HTTPError as exc:
        raise SipError("SIP-шлюз недоступен") from exc
    if resp.status_code not in {200, 201, 202}:
        raise SipError(f"SIP-шлюз вернул ошибку {resp.status_code}")
    try:
        data = resp.json()
    except ValueError as exc:
        raise SipError("Некорректный ответ SIP-шлюза") from exc
    return {
        "provider_call_id": str(data.get("provider_call_id") or "")[:64],
        "status": str(data.get("status") or "queued")[:24],
    }
