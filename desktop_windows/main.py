"""AI.Voice — Windows desktop shell (pywebview).

The window loads only the official HTTPS backend. Any other URL — http://,
another host, an embedded credential or a look-alike domain — is rejected and
replaced with the official origin before the WebView starts.

Build:
    pyinstaller --onefile --windowed --name AI.Voice desktop_windows/main.py
"""
from __future__ import annotations

import os
import sys
from urllib.parse import urlsplit

APP_NAME = "AI.Voice"
ALLOWED_ORIGIN = "https://aivoice-api.onrender.com"
ALLOWED_HOST = "aivoice-api.onrender.com"
ALLOWED_PORTS = (None, 443)


def is_allowed_url(url: str | None) -> bool:
    """True only for HTTPS URLs on the official host and port."""
    raw = str(url or "").strip()
    if not raw or any(ch.isspace() for ch in raw):
        return False
    try:
        parts = urlsplit(raw)
        port = parts.port
    except (ValueError, UnicodeError):
        return False
    if parts.scheme.lower() != "https":
        return False
    if (parts.hostname or "").lower() != ALLOWED_HOST:
        return False
    if parts.username or parts.password:
        return False
    return port in ALLOWED_PORTS


def safe_url(url: str | None = None) -> str:
    """Return a validated URL, falling back to the official origin."""
    candidate = str(url or "").strip() or ALLOWED_ORIGIN
    return candidate if is_allowed_url(candidate) else ALLOWED_ORIGIN


def main() -> None:
    target = safe_url(os.getenv("AIVOICE_URL", ALLOWED_ORIGIN))

    import webview

    window = webview.create_window(
        APP_NAME,
        target,
        width=1280,
        height=820,
        min_size=(420, 640),
        background_color="#080A0F",
        text_select=True,
        confirm_close=False,
    )

    def _guard(_window=None) -> None:
        """Block navigation away from the official HTTPS origin."""
        try:
            current = window.get_current_url()
        except Exception:
            return
        if current and not is_allowed_url(current):
            try:
                window.load_url(ALLOWED_ORIGIN)
            except Exception:
                pass

    try:
        window.events.loaded += _guard
    except Exception:
        pass  # older pywebview builds: the validated start URL still applies

    webview.start(debug=False)


if __name__ == "__main__":
    sys.exit(main())
