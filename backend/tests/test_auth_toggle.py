"""AUTH_ENABLED switch: guest cabinet when off, mandatory JWT when on.

The rest of the suite runs with ``AUTH_ENABLED=true`` (see conftest.py) and
keeps guarding the real authorization. These tests flip the same switch per
test, exactly like the deployment does with one environment variable.
"""
from __future__ import annotations

from app import deps
from app.routers import admin as admin_router


def _demo_mode(monkeypatch) -> None:
    """Turn the guest cabinet on for one test (backend modules read the flag)."""
    monkeypatch.setattr(deps, "AUTH_ENABLED", False)
    monkeypatch.setattr(admin_router, "AUTH_ENABLED", False)


def _auth_mode(monkeypatch) -> None:
    monkeypatch.setattr(deps, "AUTH_ENABLED", True)
    monkeypatch.setattr(admin_router, "AUTH_ENABLED", True)


def test_guest_cabinet_opens_without_a_token(client, monkeypatch):
    _demo_mode(monkeypatch)
    me = client.get("/api/auth/me")
    assert me.status_code == 200, me.text
    body = me.json()
    assert body["user"]["role"] == "SUPER_ADMIN"
    assert body["entitlements"]["unlimited"] is True
    # A protected admin route answers with data instead of 401.
    assert client.get("/api/admin/stats").status_code == 200


def test_guest_cabinet_ignores_a_stale_token(client, monkeypatch):
    _demo_mode(monkeypatch)
    me = client.get(
        "/api/auth/me", headers={"Authorization": "Bearer not-a-real-token"}
    )
    assert me.status_code == 200
    assert me.json()["user"]["role"] == "SUPER_ADMIN"


def test_demo_mode_never_reveals_the_admin_password(client, monkeypatch):
    _demo_mode(monkeypatch)
    assert client.get("/api/admin/password/current").status_code == 403
    assert client.post("/api/admin/password/rotate").status_code == 403


def test_switch_back_restores_mandatory_authorization(client, monkeypatch):
    _auth_mode(monkeypatch)
    assert client.get("/api/auth/me").status_code == 401
    assert client.get("/api/admin/stats").status_code == 401


def test_health_reports_the_active_mode(client):
    payload = client.get("/api/health").json()
    assert "auth_enabled" in payload
    assert isinstance(payload["auth_enabled"], bool)
