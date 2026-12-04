"""Quantity modal (1–25) + SBP payment + mobile overflow check."""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

BASE = os.environ.get("VOICEAI_URL", "http://127.0.0.1:8000")
OUT = Path(__file__).resolve().parent.parent / "docs" / "screenshots"
OUT.mkdir(parents=True, exist_ok=True)
PHONE = f"77{int(time.time()) % 1000000000:09d}"
PHONE_MOBILE = f"76{int(time.time()) % 1000000000:09d}"


def register(page, phone: str = PHONE) -> None:
    page.locator("#loginBtn").click()
    page.locator('[data-auth-tab="register"]').click()
    page.locator("#authPhone").fill(phone)
    page.locator("#authPassword").fill("StrongPass123")
    page.locator("#authSubmit").click()
    expect(page.locator("#verifyStep")).to_be_visible(timeout=10000)
    page.locator("#verifySubmit").click()
    expect(page.locator("#userChip")).to_be_visible(timeout=10000)


def main() -> int:
    errors: list[str] = []
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 1000})
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.on("console", lambda msg: errors.append(f"console: {msg.text}") if msg.type == "error" else None)
        page.goto(BASE, wait_until="networkidle")
        register(page)

        page.locator("#services").scroll_into_view_if_needed()
        card = page.locator(".service-card", has_text="Шаблонные демо-макеты")
        card.scroll_into_view_if_needed()
        page.wait_for_timeout(600)
        expect(card.locator("button", has_text="Выбрать и оформить")).to_be_visible()
        card.locator("button", has_text="Выбрать и оформить").click()

        modal = page.locator("#orderModal")
        expect(modal).to_be_visible()
        expect(page.locator("#orderQtyLabel")).to_have_text("1 шт.")
        expect(page.locator("#orderAmount")).to_have_text("45 ₽")

        for _ in range(3):
            page.locator("#orderQtyPlus").click()
        expect(page.locator("#orderQtyLabel")).to_have_text("4 шт.")
        expect(page.locator("#orderAmount")).to_have_text("180 ₽")

        page.locator("#orderQtyRange").fill("25")
        expect(page.locator("#orderQtyLabel")).to_have_text("25 шт.")
        expect(page.locator("#orderAmount")).to_have_text("1 125 ₽")
        expect(page.locator("#orderQtyPlus")).to_be_disabled()
        page.locator("#orderQtyPlus").click(force=True)
        expect(page.locator("#orderAmount")).to_have_text("1 125 ₽")
        page.screenshot(path=str(OUT / "desktop-order-modal.png"))

        page.locator("#orderQtyRange").fill("10")
        expect(page.locator("#orderAmount")).to_have_text("450 ₽")
        page.locator("#bankGrid button", has_text="Сбербанк").click()
        page.locator("#orderCreate").click()
        expect(page.locator("#orderStep2")).to_be_visible(timeout=10000)
        expect(page.locator("#orderAmount2")).to_have_text("450 ₽")
        expect(page.locator("#orderQuantity2")).to_have_text("10 шт.")
        print("ORDER:", page.locator("#orderComment").inner_text(), "AMOUNT:", page.locator("#orderAmount2").inner_text())
        page.screenshot(path=str(OUT / "desktop-order-sbp.png"))
        page.locator("#orderSent").click()
        page.wait_for_timeout(900)
        print("PAY STATUS:", page.locator("#orderStatus").inner_text())
        page.locator('[data-close-modal="orderModal"]').click()

        # Combo unit label + compare price.
        combo = page.locator(".service-card", has_text="Комбо: Демо-макет + Личный текст")
        combo.locator("button", has_text="Выбрать и оформить").click()
        expect(page.locator("#orderQtyWrap")).to_be_visible()
        page.locator("#orderQtyRange").fill("25")
        expect(page.locator("#orderQtyLabel")).to_have_text("25 комплектов")
        expect(page.locator("#orderAmount")).to_have_text("1 500 ₽")
        expect(page.locator("#orderCompare")).to_contain_text("1 750 ₽")
        page.locator('[data-close-modal="orderModal"]').click()

        mobile = browser.new_page(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
        mobile.goto(BASE, wait_until="networkidle")
        register(mobile, PHONE_MOBILE)
        mobile.locator("#services").scroll_into_view_if_needed()
        mobile.locator(".service-card", has_text="Шаблонные демо-макеты").scroll_into_view_if_needed()
        mobile.wait_for_timeout(500)
        mobile.locator(".service-card", has_text="Шаблонные демо-макеты").locator("button", has_text="Выбрать и оформить").click()
        expect(mobile.locator("#orderModal")).to_be_visible()
        mobile.screenshot(path=str(OUT / "mobile-order-modal.png"))
        width = mobile.evaluate("document.documentElement.scrollWidth")
        inner = mobile.evaluate("window.innerWidth")
        print("MOBILE WIDTH:", width, "INNER:", inner)
        if width > inner + 1:
            print("FAIL: horizontal overflow")
            return 1

        browser.close()
    if errors:
        print("ERRORS:", errors[:5])
        return 1
    print("QTY + ORDER MODAL OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
