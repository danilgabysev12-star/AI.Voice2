"""Payment modal (fixed-price service) + responsive overflow check."""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

BASE = os.environ.get("VOICEAI_URL", "http://127.0.0.1:8000")
OUT = Path(__file__).resolve().parent.parent / "docs" / "screenshots"
OUT.mkdir(parents=True, exist_ok=True)
PHONE = f"78{int(time.time()) % 1000000000:09d}"


def main() -> int:
    errors: list[str] = []
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 1000})
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.goto(BASE, wait_until="networkidle")

        page.locator("#loginBtn").click()
        page.locator('[data-auth-tab="register"]').click()
        page.locator("#authPhone").fill(PHONE)
        page.locator("#authPassword").fill("StrongPass123")
        page.locator("#authSubmit").click()
        expect(page.locator("#verifyStep")).to_be_visible(timeout=10000)
        page.locator("#verifySubmit").click()
        expect(page.locator("#userChip")).to_be_visible(timeout=10000)

        page.locator("#services").scroll_into_view_if_needed()
        card = page.locator(".service-card", has_text="Тариф ИИ-Звонки: Старт")
        card.locator("button", has_text="Оплатить по СБП").click()
        expect(page.locator("#orderModal")).to_be_visible()
        expect(page.locator("#orderAmount")).to_have_text("4 900 ₽")
        expect(page.locator("#orderQtyWrap")).to_be_hidden()
        page.locator("#bankGrid button", has_text="Т-Банк").click()
        page.screenshot(path=str(OUT / "desktop-pay-step1.png"))
        page.locator("#orderCreate").click()
        expect(page.locator("#orderStep2")).to_be_visible(timeout=10000)
        print("ORDER:", page.locator("#orderComment").inner_text(), "AMOUNT:", page.locator("#orderAmount2").inner_text())
        page.screenshot(path=str(OUT / "desktop-pay-step2.png"))
        page.locator("#orderSent").click()
        page.wait_for_timeout(800)
        print("PAY STATUS:", page.locator("#orderStatus").inner_text())

        mobile = browser.new_page(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
        mobile.goto(BASE, wait_until="networkidle")
        mobile.wait_for_timeout(600)
        width = mobile.evaluate("document.documentElement.scrollWidth")
        inner = mobile.evaluate("window.innerWidth")
        print("MOBILE WIDTH:", width, "INNER:", inner)
        if width > inner + 1:
            print("FAIL: horizontal overflow")
            return 1
        browser.close()

    if errors:
        print("ERRORS:", errors[:10])
        return 1
    print("PAYMENT + MOBILE OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
