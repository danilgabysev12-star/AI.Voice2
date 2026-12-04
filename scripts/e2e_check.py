"""End-to-end product check through the real UI (Playwright)."""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

from dotenv import dotenv_values
from playwright.sync_api import expect, sync_playwright

BASE = os.environ.get("VOICEAI_URL", "http://127.0.0.1:8000")
ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "screenshots"
OUT.mkdir(parents=True, exist_ok=True)
ENV = dotenv_values(ROOT / ".env")
ADMIN_PHONE = ENV.get("SUPERADMIN_PHONE", "79241628305")
ADMIN_PASSWORD = ENV.get("SUPERADMIN_PASSWORD", "")
USER_PHONE = f"79{int(time.time()) % 1000000000:09d}"
USER_PASSWORD = "StrongPass123"


def login(page, phone: str, password: str) -> None:
    page.locator("#loginBtn").click()
    page.locator("#authPhone").fill(phone)
    page.locator("#authPassword").fill(password)
    page.locator("#authSubmit").click()
    expect(page.locator("#userChip")).to_be_visible(timeout=10000)


def main() -> int:
    if not ADMIN_PASSWORD:
        print("No SUPERADMIN_PASSWORD in .env")
        return 2
    errors: list[str] = []
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 1000})
        page.on("console", lambda msg: errors.append(f"console.{msg.type}: {msg.text}") if msg.type == "error" else None)
        page.on("pageerror", lambda exc: errors.append(f"pageerror: {exc}"))
        page.goto(BASE, wait_until="networkidle")
        page.wait_for_timeout(1200)

        # 1. Register through the UI.
        page.locator("#loginBtn").click()
        page.locator('[data-auth-tab="register"]').click()
        page.locator("#authPhone").fill(USER_PHONE)
        page.locator("#authPassword").fill(USER_PASSWORD)
        page.locator("#authName").fill("Данил")
        page.locator("#authSubmit").click()
        expect(page.locator("#verifyStep")).to_be_visible(timeout=10000)
        page.locator("#verifySubmit").click()
        expect(page.locator("#userChip")).to_be_visible(timeout=10000)
        print("OK register", USER_PHONE)

        # 2. Trial call with a typed question.
        page.locator("#call").scroll_into_view_if_needed()
        page.wait_for_timeout(500)
        page.locator("#callStartBtn").click()
        expect(page.locator("#transcript .bubble.ai").first).to_be_visible(timeout=10000)
        page.locator("#callInput").fill("Сколько стоит тариф и есть ли тест?")
        page.locator("#callSend").click()
        expect(page.locator("#transcript .bubble.ai")).to_have_count(2, timeout=15000)
        page.wait_for_timeout(3500)
        reply = page.locator("#transcript .bubble.ai").last.inner_text()
        print("OK call reply:", reply[:120].replace("\n", " "))
        page.screenshot(path=str(OUT / "desktop-call-active.png"))
        page.locator("#callEndBtn").click()
        page.wait_for_timeout(1200)
        print("OK call ended; entitlement:", page.locator("#entitlementValue").inner_text())

        # 3. Create + submit an SBP order via API (token from the logged-in UI).
        token = page.evaluate("localStorage.getItem('dv_token')")
        order = page.evaluate(
            """async (token) => {
                const r = await fetch('/api/orders', {method:'POST', headers:{'Content-Type':'application/json','Authorization':'Bearer '+token}, body: JSON.stringify({service_id:'start', bank:'Сбербанк'})});
                const data = await r.json();
                await fetch('/api/orders/' + data.order.public_id + '/submit', {method:'POST', headers:{'Authorization':'Bearer '+token}});
                return data.order;
            }""",
            token,
        )
        print("OK order submitted:", order["public_id"])

        # 4. Mockup generation.
        page.locator("#mockup").scroll_into_view_if_needed()
        page.locator("#mockupName").fill("АвтоПлюс")
        page.locator("#mockupNiche").select_option("auto")
        page.locator("#mockupGenerate").click()
        expect(page.locator("#previewFrame iframe")).to_be_visible(timeout=10000)
        page.wait_for_timeout(1000)
        page.screenshot(path=str(OUT / "desktop-mockup-generated.png"))
        print("OK mockup generated")

        # 5. Support widget.
        page.locator("#supportFab").click()
        page.locator("#supportChips button", has_text="Шаблонные макеты").click()
        expect(page.locator("#supportMessages .bubble.ai")).to_have_count(2, timeout=15000)
        page.wait_for_timeout(3000)
        print("OK support:", page.locator("#supportMessages .bubble.ai").last.inner_text()[:90].replace("\n", " "))
        page.screenshot(path=str(OUT / "desktop-support-reply.png"))
        page.locator("#supportClose").click()

        # 6. Admin login, confirm payment.
        page.locator("#userChipBtn").click()
        page.locator('#userMenu [data-menu="logout"]').click()
        page.wait_for_timeout(600)
        login(page, ADMIN_PHONE, ADMIN_PASSWORD)
        page.locator("#userChipBtn").click()
        expect(page.locator("#menuAdmin")).to_be_visible(timeout=8000)
        page.locator('#userMenu [data-menu="admin"]').click()
        page.wait_for_timeout(1200)
        row = page.locator(".admin-order", has_text=order["public_id"])
        expect(row).to_be_visible(timeout=8000)
        row.locator("button", has_text="Подтвердить").click()
        page.wait_for_timeout(1500)
        page.screenshot(path=str(OUT / "desktop-admin.png"))
        print("OK admin confirmed", order["public_id"])

        stats = page.evaluate("fetch('/api/admin/stats', {headers:{'Authorization':'Bearer '+localStorage.getItem('dv_token')}}).then(r=>r.json())")
        print("STATS:", stats)
        if stats.get("orders_confirmed", 0) < 1:
            print("FAIL: order was not confirmed")
            return 1

        browser.close()
    if errors:
        print("CONSOLE ERRORS:")
        for line in errors[:20]:
            print(" -", line)
        return 1
    print("E2E OK, NO CONSOLE ERRORS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
