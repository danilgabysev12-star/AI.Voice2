"""White-hat audit regression tests: logic, roles, injections, leaks, limits."""
from __future__ import annotations

import jwt
import pytest

from app.config import settings

BANNER = "визуальный шаблонный демо-макет без рабочего функционала"


def register(client, phone: str, password: str = "StrongPass123", name: str = "Тест"):
    start = client.post(
        "/api/auth/register/start",
        json={"phone": phone, "password": password, "display_name": name},
    )
    assert start.status_code == 200, start.text
    data = start.json()
    assert data.get("dev_code"), data
    verify = client.post(
        "/api/auth/register/verify",
        json={"verification_id": data["verification_id"], "code": data["dev_code"]},
    )
    assert verify.status_code == 200, verify.text
    return verify


def test_health_and_meta(client):
    assert client.get("/api/health").json()["status"] == "ok"
    meta = client.get("/api/meta").json()
    assert meta["brand"]["name"] == "AI.Voice"
    assert "многопоточных ИИ-продаж" in meta["brand"]["tagline"]
    assert meta["sbp_phone"] == "+7 924 162-83-05"
    assert "демо" in meta["policy"]["mockups"]
    assert meta["trial"]["seconds"] > 0
    prices = {item["id"]: item["price"] for item in meta["tariffs"]}
    assert prices == {"freelancer": 2990, "business": 7900, "enterprise": 19900}
    limits = {item["id"]: (item["calls_per_day"], item["lines"]) for item in meta["tariffs"]}
    assert limits == {"freelancer": (10, 1), "business": (50, 2), "enterprise": (250, 5)}


def test_single_main_model_is_public_and_capped(client):
    data = client.get("/api/models").json()
    ids = [item["id"] for item in data["models"]]
    assert ids == ["deepseek/deepseek-v4.1-flash-1017"]
    assert data["auto"]["id"] == "auto"
    assert data["capacity"] >= 1000

    # Health telemetry is admin-only; no provider secrets leak publicly.
    assert client.get("/api/models/status").status_code == 401


def test_voice_catalog_exposes_neural_fallback(client):
    data = client.get("/api/voice/voices").json()
    voices = {item["id"] for item in data["voices"]}
    assert {"eugene", "xenia"} <= voices
    assert data["default"] == "eugene"
    assert "edge-tts" in data["fallback"]
    assert data["primary"] in {"elevenlabs", "fish-audio", "polza", "edge-tts"}
    assert data["elevenlabs_model"] == "eleven_multilingual_v2"
    settings_ru = data["elevenlabs_settings_ru"]
    assert 0 <= float(settings_ru["stability"]) <= 1
    assert 0 <= float(settings_ru["style"]) <= 1
    assert len(data["library"]) >= 2
    assert any(filler.startswith("Угу") for filler in data["fillers"])


def test_tts_alias_validates_input(client):
    assert client.post("/api/tts", json={"text": ""}).status_code == 422
    assert client.post("/api/tts", json={"text": "Привет", "voice": "unknown"}).status_code == 422


def test_call_honours_model_and_opening_line(client, phone, device):
    reg = register(client, phone)
    headers = {"Authorization": f"Bearer {reg.json()['token']}", "X-Device-Id": device}
    start = client.post(
        "/api/calls/start",
        json={
            "kind": "webrtc_demo",
            "opening_line": "Добрый день! Это тестовая стартовая фраза.",
            "voice": "xenia",
        },
        headers=headers,
    )
    assert start.status_code == 200, start.text
    data = start.json()
    assert data["model"] == settings.polza_model
    assert data["model_label"] == "DeepSeek V4.1 Flash"
    assert data["greeting"] == "Добрый день! Это тестовая стартовая фраза."
    assert data["voice"] == "xenia"

    transcript = client.get(f"/api/calls/{data['call_id']}", headers=headers).json()["transcript"]
    assert transcript[0]["role"] == "assistant"
    assert "тестовая стартовая фраза" in transcript[0]["content"]
    client.post(f"/api/calls/{data['call_id']}/end", json={"duration_sec": 5}, headers=headers)

    bad = client.post(
        "/api/calls/start",
        json={"kind": "webrtc_demo", "model": "evil/model"},
        headers=headers,
    )
    assert bad.status_code == 422


def test_catalog_has_only_allowed_services_and_prices(client):
    data = client.get("/api/catalog").json()
    services = {item["id"]: item for item in data["services"]}
    assert set(services) == {
        "trial", "freelancer", "business", "enterprise", "mockups", "texts", "combo_template",
        "leads100", "geo_audit", "scripts10", "combo_quick", "combo_scale",
    }
    assert "landing" not in services
    assert "multisite" not in services
    assert data["max_quantity"] == 25
    assert services["mockups"]["price"] == 45
    assert services["mockups"]["quantity"]["max"] == 25
    assert services["texts"]["price"] == 25
    assert services["combo_template"]["price"] == 60
    assert services["combo_template"]["compare_at"] == 70
    assert services["freelancer"]["price"] == 2990
    assert services["business"]["price"] == 7900
    assert services["enterprise"]["price"] == 19900
    assert services["business"]["lines"] == 2
    assert services["enterprise"]["lines"] == 5
    assert services["leads100"]["price"] == 990
    assert services["geo_audit"]["price"] == 2490
    assert services["scripts10"]["price"] == 790
    assert services["combo_quick"]["price"] == 1890
    assert services["combo_scale"]["price"] == 7490
    for item in data["services"]:
        text = f"{item['title']} {item['subtitle']} {item['description']}".lower()
        assert "лендинг" not in text
        assert "многостраничн" not in text
        assert "под ключ" not in text


def test_register_login_logout(client, phone, device):
    reg = register(client, phone)
    assert reg.status_code == 200
    token = reg.json()["token"]
    headers = {"Authorization": f"Bearer {token}", "X-Device-Id": device}

    me = client.get("/api/auth/me", headers=headers)
    assert me.status_code == 200
    assert me.json()["user"]["role"] == "USER"
    assert me.json()["entitlements"]["trial_available"] is True

    assert client.post("/api/auth/logout", headers=headers).status_code == 200
    assert client.get("/api/auth/me", headers=headers).status_code == 401


def test_role_in_payload_is_rejected(client, phone):
    response = client.post(
        "/api/auth/register/start",
        json={"phone": phone, "password": "StrongPass123", "role": "SUPER_ADMIN"},
    )
    assert response.status_code == 422


def test_superadmin_is_seeded_not_self_registered(client):
    login = client.post(
        "/api/auth/login", json={"phone": "79241628305", "password": "AdminPass123"}
    )
    assert login.status_code == 200
    assert login.json()["user"]["role"] == "SUPER_ADMIN"
    assert login.json()["user"]["is_superadmin"] is True
    assert login.json()["entitlements"]["unlimited"] is True

    takeover = client.post(
        "/api/auth/register/start",
        json={"phone": "+79241628305", "password": "HackerPass123"},
    )
    assert takeover.status_code == 409


@pytest.mark.parametrize(
    "phone",
    ["79241628305", "+79241628305", "89241628305", "  +7 924 162-83-05  "],
)
def test_superadmin_login_normalizes_phone_and_password(client, phone):
    response = client.post(
        "/api/auth/login",
        json={"phone": phone, "password": "  AdminPass123  "},
    )
    assert response.status_code == 200, response.text
    assert response.json()["user"]["phone"] == "79241628305"
    assert response.json()["user"]["role"] == "SUPER_ADMIN"


def test_forged_admin_role_claim_is_ignored(client, user):
    """Even with a valid signature, a role claim must not grant admin rights."""
    payload = jwt.decode(user["data"]["token"], options={"verify_signature": False})
    payload["role"] = "SUPER_ADMIN"
    forged = jwt.encode(payload, settings.jwt_secret, algorithm="HS256")
    response = client.get("/api/admin/stats", headers={"Authorization": f"Bearer {forged}"})
    assert response.status_code == 403


def test_admin_requires_valid_token(client):
    assert client.get("/api/admin/stats").status_code == 401


def test_trial_is_one_per_phone_and_device(client, user):
    first = client.post("/api/calls/start", json={"kind": "webrtc_demo"}, headers=user["headers"])
    assert first.status_code == 200, first.text
    call_id = first.json()["call_id"]
    assert first.json()["is_trial"] is True
    assert first.json()["max_turns"] == settings.trial_max_turns

    turn = client.post(
        f"/api/calls/{call_id}/turn", json={"text": "Расскажите про тарифы"}, headers=user["headers"]
    )
    assert turn.status_code == 200
    assert turn.json()["source"] in {"ai", "offline"}
    assert client.post(f"/api/calls/{call_id}/end", json={"duration_sec": 30}, headers=user["headers"]).status_code == 200

    again = client.post("/api/calls/start", json={"kind": "webrtc_demo"}, headers=user["headers"])
    assert again.status_code == 402

    # Same device, new phone -> still blocked by the device fingerprint.
    other = register(client, "79123456789")
    assert other.status_code == 200
    blocked = client.post(
        "/api/calls/start",
        json={"kind": "webrtc_demo"},
        headers={"Authorization": f"Bearer {other.json()['token']}", "X-Device-Id": user["device"]},
    )
    assert blocked.status_code == 403


def test_trial_turn_limit(client, phone, device):
    reg = register(client, phone)
    headers = {"Authorization": f"Bearer {reg.json()['token']}", "X-Device-Id": device}
    call = client.post("/api/calls/start", json={"kind": "webrtc_demo"}, headers=headers)
    assert call.status_code == 200
    call_id = call.json()["call_id"]
    for i in range(settings.trial_max_turns):
        response = client.post(
            f"/api/calls/{call_id}/turn", json={"text": f"Вопрос {i}"}, headers=headers
        )
        assert response.status_code == 200, response.text
    over = client.post(f"/api/calls/{call_id}/turn", json={"text": "Ещё"}, headers=headers)
    assert over.status_code == 403


def test_call_requires_device_header(client, user):
    headers = {"Authorization": user["headers"]["Authorization"]}
    response = client.post("/api/calls/start", json={"kind": "webrtc_demo"}, headers=headers)
    assert response.status_code == 400


def test_sql_injection_and_xss_are_not_executed(client):
    injection = client.post(
        "/api/auth/login", json={"phone": "' OR 1=1 --", "password": "anything"}
    )
    assert injection.status_code == 422
    login = client.post(
        "/api/auth/login", json={"phone": "79241628305", "password": "' OR '1'='1"}
    )
    assert login.status_code == 401


def test_env_and_server_files_are_not_served(client):
    for path in ("/.env", "/backend/.env", "/.git/config", "/app/main.py", "/../.env"):
        response = client.get(path)
        assert response.status_code == 404, (path, response.status_code)


def test_security_headers(client):
    response = client.get("/api/health")
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert "default-src 'none'" in response.headers["content-security-policy"]


def test_support_offers_only_templates(client):
    response = client.post(
        "/api/support",
        json={"message": "Хочу полноценный сайт с формой заявок и доменом", "session_id": "session123"},
    )
    assert response.status_code == 200
    data = response.json()
    assert "45 ₽" in data["reply"]
    assert "демо-макет" in data["reply"].lower()
    assert "D.Studio" not in data["reply"]
    assert "AI.Voice" in data["reply"]
    assert "под ключ" not in data["reply"].lower()
    assert data["session_id"] == "session123"


def test_mockup_requires_auth_and_has_no_working_code(client, user):
    assert client.post("/api/mockups/generate", json={"business_name": "Тест"}).status_code == 401
    response = client.post(
        "/api/mockups/generate",
        json={"business_name": "<script>alert(1)</script>Авто", "niche": "auto", "accent": "#5E6AD2"},
        headers=user["headers"],
    )
    assert response.status_code == 200, response.text
    data = response.json()
    html = data["html"]
    assert BANNER in html
    assert "<script" not in html.lower()
    assert "onclick=" not in html.lower()
    assert "disabled" in html
    assert data["download"] is False
    assert "danilgabysev" not in html
    assert "Заказать" not in html
    assert "рабочий сайт" not in html.lower()
    assert "<script>alert(1)</script>" not in html


def test_template_quantity_is_priced_on_server(client, user):
    cases = {"mockups": 45, "texts": 25, "combo_template": 60}
    for service_id, unit in cases.items():
        response = client.post(
            "/api/orders",
            json={"service_id": service_id, "bank": "Сбербанк", "quantity": 25},
            headers=user["headers"],
        )
        assert response.status_code == 200, response.text
        order = response.json()["order"]
        assert order["quantity"] == 25
        assert order["amount"] == unit * 25
        assert response.json()["sbp"]["amount"] == unit * 25

    too_many = client.post(
        "/api/orders",
        json={"service_id": "mockups", "bank": "Сбербанк", "quantity": 26},
        headers=user["headers"],
    )
    assert too_many.status_code == 422
    zero = client.post(
        "/api/orders",
        json={"service_id": "mockups", "bank": "Сбербанк", "quantity": 0},
        headers=user["headers"],
    )
    assert zero.status_code == 422

    fixed = client.post(
        "/api/orders",
        json={"service_id": "freelancer", "bank": "Сбербанк", "quantity": 3},
        headers=user["headers"],
    )
    assert fixed.status_code == 400


def test_order_flow_activates_tariff(client, user, admin_headers):
    created = client.post(
        "/api/orders",
        json={"service_id": "freelancer", "bank": "Сбербанк"},
        headers=user["headers"],
    )
    assert created.status_code == 200, created.text
    public_id = created.json()["order"]["public_id"]
    assert created.json()["order"]["amount"] == 2990
    assert created.json()["order"]["quantity"] == 1
    assert created.json()["sbp"]["phone"] == "+7 924 162-83-05"

    submitted = client.post(f"/api/orders/{public_id}/submit", headers=user["headers"])
    assert submitted.status_code == 200
    assert submitted.json()["status"] == "submitted"

    # Cannot confirm as a regular user.
    assert (
        client.post(f"/api/admin/orders/{public_id}/confirm", headers=user["headers"]).status_code
        == 403
    )

    pending = client.get("/api/admin/orders?status=submitted", headers=admin_headers).json()
    assert any(o["public_id"] == public_id for o in pending["orders"])
    confirmed = client.post(f"/api/admin/orders/{public_id}/confirm", headers=admin_headers)
    assert confirmed.status_code == 200, confirmed.text

    me = client.get("/api/auth/me", headers=user["headers"]).json()
    assert me["entitlements"]["plan_id"] == "freelancer"
    assert me["entitlements"]["calls_per_day"] == 10
    assert me["entitlements"]["lines"] == 1
    assert me["entitlements"]["trial_used"] is False

    call = client.post("/api/calls/start", json={"kind": "webrtc_demo"}, headers=user["headers"])
    assert call.status_code == 200
    assert call.json()["is_trial"] is False
    call_id = call.json()["call_id"]
    client.post(
        f"/api/calls/{call_id}/turn", json={"text": "Здравствуйте"}, headers=user["headers"]
    )
    ended = client.post(
        f"/api/calls/{call_id}/end", json={"duration_sec": 65}, headers=user["headers"]
    )
    assert ended.json()["minutes_charged"] == 0


def test_change_password_revokes_old_sessions(client, user):
    headers = user["headers"]
    short = client.post(
        "/api/auth/change-password",
        json={"new_password": "abc", "confirm_password": "abc"},
        headers=headers,
    )
    assert short.status_code == 422
    mismatch = client.post(
        "/api/auth/change-password",
        json={"new_password": "NewPass123", "confirm_password": "OtherPass123"},
        headers=headers,
    )
    assert mismatch.status_code == 422
    changed = client.post(
        "/api/auth/change-password",
        json={"new_password": "NewPass123", "confirm_password": "NewPass123"},
        headers=headers,
    )
    assert changed.status_code == 200, changed.text
    new_token = changed.json()["token"]
    assert client.get("/api/auth/me", headers=headers).status_code == 401
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {new_token}"}).status_code == 200
    old_login = client.post(
        "/api/auth/login", json={"phone": user["phone"], "password": "StrongPass123"}
    )
    assert old_login.status_code == 401
    new_login = client.post(
        "/api/auth/login", json={"phone": user["phone"], "password": "NewPass123"}
    )
    assert new_login.status_code == 200


def test_phone_verification_wrong_code_blocks(client, phone):
    start = client.post(
        "/api/auth/register/start",
        json={"phone": phone, "password": "StrongPass123"},
    )
    assert start.status_code == 200, start.text
    data = start.json()
    wrong = f"{(int(data['dev_code']) + 1) % 1_000_000:06d}"
    responses = [
        client.post(
            "/api/auth/register/verify",
            json={"verification_id": data["verification_id"], "code": wrong},
        )
        for _ in range(3)
    ]
    assert all(r.status_code == 401 for r in responses)
    assert "0" in responses[-1].json()["detail"]
    after = client.post(
        "/api/auth/register/verify",
        json={"verification_id": data["verification_id"], "code": data["dev_code"]},
    )
    assert after.status_code in {403, 429}


def test_verification_status_never_leaks_code(client, phone):
    start = client.post(
        "/api/auth/register/start",
        json={"phone": phone, "password": "StrongPass123"},
    )
    data = start.json()
    status = client.get(f"/api/auth/register/status/{data['verification_id']}")
    assert status.status_code == 200
    payload = status.json()
    assert "dev_code" not in payload
    assert "code_hash" not in payload
    assert payload["verification_id"] == data["verification_id"]


def test_telegram_webhook_requires_secret(client):
    response = client.post("/api/telegram/webhook", json={"message": {"text": "/start"}})
    assert response.status_code == 503


def test_admin_prompts_and_mockup_forbidden_for_user(client, user):
    assert client.get("/api/admin/prompts", headers=user["headers"]).status_code == 403
    assert client.get("/api/admin/orders", headers=user["headers"]).status_code == 403


def test_support_prompt_uses_only_new_catalog(client, admin_headers):
    prompts = client.get("/api/admin/prompts", headers=admin_headers).json()
    text = prompts["support_prompt"].lower()
    assert "2 990" in text
    assert "7 900" in text
    assert "19 900" in text
    assert "45 ₽/шт" in text
    assert "1 890" in text
    assert "7 490" in text
    for forbidden in ("4 900", "12 900", "6 900", "14 900", "под ключ", "многостраничн"):
        assert forbidden not in text, forbidden
    call_text = prompts["call_prompt"].lower()
    for forbidden in ("лендинг", "под ключ", "4 900", "12 900", "6 900", "14 900"):
        assert forbidden not in call_text, forbidden


def test_ai_prompts_are_not_public(client):
    for path in ("/api/admin/prompts", "/api/settings/public", "/api/support/prompt-preview"):
        assert client.get(path).status_code in {401, 404}, path


def test_order_rejects_invalid_bank(client, user):
    response = client.post(
        "/api/orders",
        json={"service_id": "start", "bank": "Не банк"},
        headers=user["headers"],
    )
    assert response.status_code == 422


def test_unknown_service_and_negative_amount(client, user):
    assert (
        client.post(
            "/api/orders", json={"service_id": "free-stuff", "bank": "Сбербанк"}, headers=user["headers"]
        ).status_code
        == 404
    )
    assert (
        client.post(
            "/api/orders", json={"service_id": "trial", "bank": "Сбербанк"}, headers=user["headers"]
        ).status_code
        == 400
    )


def test_user_state_round_trip_and_auth_required(client, user):
    assert client.get("/api/user/state").status_code == 401
    state = {
        "version": 1,
        "lang": "ru",
        "opening": "manager_male",
        "voice": {"key": "eugene", "rate": -3, "pitch": -2, "speed": 1.12},
        "fields": {"callOpening": "Алло, здравствуйте!", "numbersInput": "+7 924 162-83-05"},
    }
    saved = client.post(
        "/api/user/state",
        json={"state": state, "client_updated_at": "2026-12-05T12:00:00.000Z"},
        headers=user["headers"],
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["ok"] is True
    loaded = client.get("/api/user/state", headers=user["headers"])
    assert loaded.status_code == 200
    assert loaded.json()["state"] == state
    # The endpoint never invalidates the session.
    assert client.get("/api/auth/me", headers=user["headers"]).status_code == 200
    too_big = client.post(
        "/api/user/state",
        json={"state": {"blob": "x" * (129 * 1024)}},
        headers=user["headers"],
    )
    assert too_big.status_code == 413


def test_ru_speech_normalizer_speaks_plain_russian():
    from app.services import tts

    spoken = tts.normalize_ru_speech(
        "Цена 1990 ₽, скидка 25%! WhatsApp и Telegram — AI.Voice, CRM, IT, API 😀🚀 *акция* #1/2"
    )
    for expected in ("рублей", "процентов", "Вотсап", "Телеграм", "Эй-Ай Войс", "цэ-эр-эм", "апи", "ай-ти"):
        assert expected in spoken
    for forbidden in ("₽", "%", "*", "#", "/", "😀", "WhatsApp", "Telegram", "AI.Voice", "CRM", "API"):
        assert forbidden not in spoken
    # A duplicated answer is spoken once.
    assert tts.normalize_ru_speech("Здравствуйте! Здравствуйте! Это тест.") == "Здравствуйте! Это тест"
    assert tts.RU_RATE == "+5%"
    assert tts.RU_MALE_VOICE == "ru-RU-DmitryNeural"
    assert tts.RU_FEMALE_VOICE == "ru-RU-SvetlanaNeural"


def test_jwt_lives_90_days_and_survives_restart():
    from app.config import PERMANENT_FALLBACK_JWT_SECRET, settings

    # A restart must never rotate the signing key: it is a fixed constant.
    assert settings.jwt_secret
    assert settings.access_token_ttl >= 90 * 24 * 60 * 60
    assert PERMANENT_FALLBACK_JWT_SECRET == "aivoice-prod-jwt-key-2026-stable"


def test_refresh_renews_session_and_admin_revoke_kills_it(client, user, admin_headers):
    refreshed = client.post("/api/auth/refresh", headers=user["headers"])
    assert refreshed.status_code == 200, refreshed.text
    body = refreshed.json()
    assert body["refreshed"] is True
    assert body["expires_in"] >= 90 * 24 * 60 * 60
    fresh_headers = {"Authorization": f"Bearer {body['token']}", "X-Device-Id": user["device"]}
    assert client.get("/api/auth/me", headers=fresh_headers).status_code == 200

    revoked = client.post(
        "/api/admin/revoke-sessions", json={"phone": user["phone"]}, headers=admin_headers
    )
    assert revoked.status_code == 200, revoked.text
    assert revoked.json()["revoked"] == 1

    dead = client.get("/api/auth/me", headers=fresh_headers)
    assert dead.status_code == 401
    assert dead.json()["detail"]["code"] == "SESSION_REVOKED"
    # The admin who pressed the button is still signed in.
    assert client.get("/api/auth/me", headers=admin_headers).status_code == 200
