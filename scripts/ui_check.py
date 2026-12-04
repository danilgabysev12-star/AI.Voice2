"""UI smoke check: renders the PWA, captures console errors and screenshots."""
from __future__ import annotations

import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:8000"
OUT = Path(__file__).resolve().parent.parent / "docs" / "screenshots"
OUT.mkdir(parents=True, exist_ok=True)


def scroll_all(page) -> None:
    height = page.evaluate("document.body.scrollHeight")
    y = 0
    while y < height:
        page.evaluate(f"window.scrollTo(0, {y})")
        page.wait_for_timeout(220)
        y += 600
        height = page.evaluate("document.body.scrollHeight")
    page.evaluate("window.scrollTo(0, 0)")
    page.wait_for_timeout(500)


def main() -> int:
    errors: list[str] = []
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 1000}, device_scale_factor=1)
        page.on("console", lambda msg: errors.append(f"console.{msg.type}: {msg.text}") if msg.type == "error" else None)
        page.on("pageerror", lambda exc: errors.append(f"pageerror: {exc}"))
        page.goto(BASE, wait_until="networkidle")
        page.wait_for_timeout(2000)
        page.screenshot(path=str(OUT / "desktop-hero.png"))
        scroll_all(page)
        page.screenshot(path=str(OUT / "desktop-full.png"), full_page=True)

        page.locator("#services").scroll_into_view_if_needed()
        page.wait_for_timeout(900)
        page.screenshot(path=str(OUT / "desktop-services.png"))

        page.locator("#mockup").scroll_into_view_if_needed()
        page.wait_for_timeout(700)
        page.screenshot(path=str(OUT / "desktop-mockup.png"))

        page.locator("#supportFab").click()
        page.wait_for_timeout(500)
        page.screenshot(path=str(OUT / "desktop-support.png"))
        page.locator("#supportClose").click()

        page.locator("#loginBtn").click()
        page.wait_for_timeout(450)
        page.screenshot(path=str(OUT / "desktop-auth.png"))
        page.locator('[data-close-modal="authModal"]').click()

        mobile = browser.new_page(viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True, has_touch=True)
        mobile.on("console", lambda msg: errors.append(f"mobile console.{msg.type}: {msg.text}") if msg.type == "error" else None)
        mobile.on("pageerror", lambda exc: errors.append(f"mobile pageerror: {exc}"))
        mobile.goto(BASE, wait_until="networkidle")
        mobile.wait_for_timeout(1500)
        mobile.screenshot(path=str(OUT / "mobile-hero.png"))
        scroll_all(mobile)
        mobile.screenshot(path=str(OUT / "mobile-full.png"), full_page=True)

        print("TITLE:", page.title())
        print("SERVICES:", page.locator(".service-card").count())
        print("VISIBLE CARDS:", page.locator(".service-card.in").count())
        print("SERVICE TITLES:", page.locator(".service-card h3").all_inner_texts())
        print("SCREENSHOTS:", sorted(p.name for p in OUT.glob("*.png")))
        browser.close()

    if errors:
        print("ERRORS:")
        for line in errors[:20]:
            print(" -", line)
        return 1
    print("NO CONSOLE ERRORS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
