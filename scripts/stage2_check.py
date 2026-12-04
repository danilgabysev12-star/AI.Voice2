"""Stage 2 UI check: phone verification + password change + downloads."""
from __future__ import annotations

import sys
import time
from pathlib import Path

from dotenv import dotenv_values
from playwright.sync_api import expect, sync_playwright

BASE = __import__("os").environ.get("VOICEAI_URL", "http://127.0.0.1:8020")
ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "screenshots"
ENV = dotenv_values(ROOT / ".env")
PHONE = f"76{int(time.time()) % 1000000000:09d}"


def main() -> int:
    errors: list[str] = []
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 1000})
        page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.goto(BASE, wait_until="networkidle")
        page.wait_for_timeout(800)

        page.locator("#loginBtn").click()
        page.locator('[data-auth-tab="register"]').click()
        page.locator("#authPhone").fill(PHONE)
        page.locator("#authPassword").fill("StrongPass123")
        page.locator("#authSubmit").click()
        expect(page.locator("#verifyStep")).to_be_visible(timeout=10000)
        code = page.locator("#verifyCode").input_value()
        assert len(code) == 6 and code.isdigit(), code
        page.screenshot(path=str(OUT / "stage2-verify.png"))
        page.locator("#verifySubmit").click()
        expect(page.locator("#userChip")).to_be_visible(timeout=10000)
        print("OK phone verification", PHONE)

        page.locator("#userChipBtn").click()
        page.locator('#userMenu [data-menu="password"]').click()
        expect(page.locator("#passwordModal")).to_be_visible()
        page.locator("#newPassword").fill("NewPass123")
        page.locator("#confirmPassword").fill("NewPass123")
        page.wait_for_timeout(500)
        page.screenshot(path=str(OUT / "stage2-password.png"))
        page.locator("#passwordSubmit").click()
        page.wait_for_timeout(900)
        expect(page.locator("#passwordModal")).to_be_hidden()
        print("OK password change")

        downloads = page.locator(".footer-downloads a")
        expect(downloads).to_have_count(2)
        hrefs = downloads.evaluate_all("els => els.map(e => e.getAttribute('href'))")
        print("downloads", hrefs)

        # Admin sees the same password form.
        page.locator("#userChipBtn").click()
        page.locator('#userMenu [data-menu="logout"]').click()
        page.wait_for_timeout(500)
        page.locator("#loginBtn").click()
        page.locator("#authPhone").fill(ENV["SUPERADMIN_PHONE"])
        page.locator("#authPassword").fill(ENV["SUPERADMIN_PASSWORD"])
        page.locator("#authSubmit").click()
        expect(page.locator("#userChip")).to_be_visible(timeout=10000)
        page.locator("#userChipBtn").click()
        page.locator('#userMenu [data-menu="admin"]').click()
        page.wait_for_timeout(700)
        expect(page.locator("#adminChangePassword")).to_be_visible()
        page.locator("#adminChangePassword").click()
        expect(page.locator("#passwordModal")).to_be_visible()
        page.locator('[data-close-modal="passwordModal"]').click()
        print("OK admin password form")

        browser.close()
    if errors:
        print("ERRORS:", errors[:8])
        return 1
    print("STAGE2 UI OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
