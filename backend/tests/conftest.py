"""Test bootstrap: isolated DB, deterministic secrets, limiter disabled."""
from __future__ import annotations

import itertools
import os
import tempfile

TMP_DIR = tempfile.mkdtemp(prefix="dvoice-test-")
os.environ["APP_ENV"] = "test"
os.environ["DVOICE_DB_PATH"] = os.path.join(TMP_DIR, "test.sqlite3")
os.environ["JWT_SECRET"] = "test-secret-" + "x" * 56
os.environ["SUPERADMIN_PHONE"] = "79241628305"
os.environ["SUPERADMIN_PASSWORD"] = "AdminPass123"
os.environ["POLZA_API_KEY"] = ""
os.environ["SIP_ENABLED"] = "false"
os.environ["ALLOWED_ORIGINS"] = ""
os.environ["ALLOWED_HOSTS"] = ""
os.environ["TRUST_PROXY"] = "false"
os.environ["PHONE_VERIFICATION_PROVIDER"] = "dev"
os.environ["ADMIN_INITIAL_PASSWORD"] = ""
os.environ["PASSWORD_ROTATION_ENABLED"] = "false"
os.environ["ADMIN_PASSWORD_FILE"] = os.path.join(TMP_DIR, "current_admin_pass.txt")
# The security suite exercises the REAL mandatory authorization (401 without a
# token, revoked sessions, role escalation). The temporary guest cabinet is
# covered separately in test_auth_toggle.py, which flips the switch per test.
os.environ["AUTH_ENABLED"] = "true"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402
from app.ratelimit import limiter  # noqa: E402

limiter.enabled = False
_counter = itertools.count(1)


@pytest.fixture(scope="session")
def client():
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def phone():
    return f"79{900000000 + next(_counter):09d}"


@pytest.fixture
def device():
    return f"{next(_counter):032x}"[:32].ljust(32, "0")


@pytest.fixture
def user(client, phone, device):
    start = client.post(
        "/api/auth/register/start",
        json={"phone": phone, "password": "StrongPass123", "display_name": "Тест"},
    )
    assert start.status_code == 200, start.text
    verification = start.json()
    assert verification["provider"] == "dev"
    response = client.post(
        "/api/auth/register/verify",
        json={"verification_id": verification["verification_id"], "code": verification["dev_code"]},
    )
    assert response.status_code == 200, response.text
    data = response.json()
    headers = {
        "Authorization": f"Bearer {data['token']}",
        "X-Device-Id": device,
    }
    return {"data": data, "headers": headers, "phone": phone, "device": device}


@pytest.fixture
def admin_headers(client):
    response = client.post(
        "/api/auth/login", json={"phone": "79241628305", "password": "AdminPass123"}
    )
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['token']}", "X-Device-Id": "a" * 32}
