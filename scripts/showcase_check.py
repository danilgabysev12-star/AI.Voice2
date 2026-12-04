"""AI.Voice — showcase screenshots of the call studio, model selector and admin."""
from __future__ import annotations

import sys
import time
from pathlib import Path

from dotenv import dotenv_values
from playwright.sync_api import expect, sync_playwright

BASE = "http://127.0.0.1:8000"
ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "screenshots"
OUT.mkdir(parents=True, exist_ok=True)
ENV = dotenv_values(ROOT / ".env")
ADMIN_PHONE = ENV.get("SUPERADMIN_PHONE", "79241628305")
ADMIN_PASSWORD = ENV.get("SUPERADMIN_PASSWORD", "")


def login(page, phone: str, password: str) -> None:
    page.locator("#loginBtn").click()
    page.locator("#authPhone").fill(phone)
    page.locator("#authPassword").fill(password)
    page.locator("#authSubmit").click()
    expect(page.locator("#userChip")).to_be_visible(timeout=15000)


def goto_section(page, selector: str, offset: int = 96) -> None:
    page.evaluate(
        """([sel, off]) => {
            const el = document.querySelector(sel);
            if (!el) return;
            const top = el.getBoundingClientRect().top + window.scrollY - off;
            window.scrollTo({ top, behavior: 'instant' });
        }""",
        [selector, offset],
    )
    page.wait_for_timeout(650)


def snap(page, name: str) -> None:
    page.evaluate("document.querySelector('#toast')?.classList.remove('show')")
    page.wait_for_timeout(250)
    page.screenshot(path=str(OUT / name))


def main() -> int:
    if not ADMIN_PASSWORD:
        print("No SUPERADMIN_PASSWORD in .env")
        return 2
    errors: list[str] = []
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 1000})
        page.on("pageerror", lambda exc: errors.append(f"pageerror: {exc}"))
        page.on("console", lambda msg: errors.append(f"console: {msg.text}") if msg.type == "error" else None)
        page.goto(BASE, wait_until="networkidle")
        login(page, ADMIN_PHONE, ADMIN_PASSWORD)
        page.wait_for_timeout(800)

        page.locator("#call").scroll_into_view_if_needed()
        page.wait_for_timeout(700)
        goto_section(page, "#call")

        # Custom opening line + specific model + female voice.
        page.locator("#callModel").select_option("deepseek/deepseek-v4.1-flash-1017")
        page.locator("#callOpening").fill(
            "Добрый день! Это Алексей из AI.Voice. Удобно две минуты — расскажу, как автоматизировать обзвон?"
        )
        page.locator("#voiceSelect").select_option("svetlana")
        page.locator("#voiceRate").fill("10")
        page.locator("#voicePitch").fill("2")
        page.wait_for_timeout(400)
        snap(page, "desktop-call-builder.png")

        page.locator("#voiceTestBtn").click()
        page.wait_for_timeout(600)
        snap(page, "desktop-voice-test.png")
        page.wait_for_timeout(2500)

        page.locator("#callStartBtn").click()
        expect(page.locator("#transcript .bubble.ai").first).to_be_visible(timeout=15000)
        page.wait_for_timeout(1200)
        snap(page, "desktop-call-greeting.png")

        page.locator("#callInput").fill("Сколько стоит тариф и есть ли бесплатный тест?")
        page.locator("#callSend").click()
        expect(page.locator("#transcript .bubble.ai")).to_have_count(2, timeout=20000)
        page.wait_for_timeout(2200)
        print("REPLY:", page.locator("#transcript .bubble.ai").last.inner_text()[:140].replace("\n", " "))
        snap(page, "desktop-call-active.png")
        page.locator("#callEndBtn").click()
        page.wait_for_timeout(1200)

        page.locator("#userChipBtn").click()
        page.locator('#userMenu [data-menu="admin"]').click()
        page.wait_for_timeout(1600)
        goto_section(page, "#admin")
        snap(page, "desktop-admin.png")
        print("MODELS:", page.locator(".model-row").count())

        mobile = browser.new_page(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True, device_scale_factor=2)
        mobile.on("pageerror", lambda exc: errors.append(f"mobile pageerror: {exc}"))
        mobile.goto(BASE, wait_until="networkidle")
        login(mobile, ADMIN_PHONE, ADMIN_PASSWORD)
        mobile.locator("#call").scroll_into_view_if_needed()
        mobile.wait_for_timeout(900)
        goto_section(mobile, ".builder", 124)
        mobile.evaluate("document.querySelector('#toast')?.classList.remove('show')")
        mobile.wait_for_timeout(250)
        mobile.screenshot(path=str(OUT / "mobile-call-builder.png"))
        width = mobile.evaluate("document.documentElement.scrollWidth")
        inner = mobile.evaluate("window.innerWidth")
        print("MOBILE WIDTH:", width, "INNER:", inner)
        if width > inner + 1:
            print("FAIL: horizontal overflow")
            return 1
        browser.close()

    if errors:
        print("ERRORS:", errors[:8])
        return 1
    print("SHOWCASE OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
