"""AI.Voice — Windows desktop shell (pywebview).

The window loads only the official HTTPS backend. Any other URL — http://,
another host, an embedded credential or a look-alike domain — is rejected and
replaced with the official origin before the WebView starts.

Build:
    pyinstaller --onefile --windowed --name AI.Voice desktop_windows/main.py
"""
from __future__ import annotations

import inspect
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


def _storage_dir() -> str:
    """Persistent WebView profile directory on the user's disk.

    localStorage (session token, cabinet state, templates, typed texts) lives in
    this folder. It must be real user-profile storage and it must be writable,
    otherwise WebView2 silently falls back to a throw-away profile and the login
    is lost on every window close. Two standard locations are tried and both are
    write-probed before use.
    """
    local_appdata = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    candidates = [
        os.path.join(os.path.expanduser("~"), ".aivoice_profile"),
        os.path.join(local_appdata, "AI.Voice", "profile"),
    ]
    for folder in candidates:
        try:
            os.makedirs(folder, exist_ok=True)
            probe = os.path.join(folder, ".write_probe")
            with open(probe, "w", encoding="utf-8") as handle:
                handle.write("ok")
            os.remove(probe)
            return folder
        except OSError:
            continue
    return os.path.expanduser("~")


def _accepts(func, name: str) -> bool:
    """True when the callable really has a keyword parameter ``name``.

    pywebview moved ``private_mode`` / ``storage_path`` between ``start()`` and
    ``create_window()`` across major versions. Passing them blindly raises
    TypeError on the wrong build, and silently *not* passing them makes the
    WebView start private — which wipes localStorage (session token, cabinet
    state, templates) on every window close. So probe the signature instead.
    """
    try:
        params = inspect.signature(func).parameters
    except (TypeError, ValueError):
        return False
    return name in params or any(p.kind is p.VAR_KEYWORD for p in params.values())


def main() -> None:
    target = safe_url(os.getenv("AIVOICE_URL", ALLOWED_ORIGIN))
    storage_dir = _storage_dir()

    import webview

    window_kwargs = {
        "width": 1280,
        "height": 820,
        "min_size": (420, 640),
        "background_color": "#080A0F",
        "text_select": True,
        "confirm_close": False,
    }
    start_kwargs: dict[str, object] = {}

    # Permanent profile, never private mode: localStorage holds the login token
    # and the cabinet state, and private mode wiped it on every window close.
    # Both entry points get the flag when they support it, so whichever
    # pywebview version is bundled the profile stays on disk.
    for name, value in (("private_mode", False), ("storage_path", storage_dir)):
        if _accepts(webview.create_window, name):
            window_kwargs[name] = value
        if _accepts(webview.start, name):
            start_kwargs[name] = value
    # Hard requirement for the bundled pywebview (6.x): start() accepts both, so
    # the values are forced even if a probe above ever returns a false negative.
    if _accepts(webview.start, "private_mode"):
        start_kwargs.setdefault("private_mode", False)
    if _accepts(webview.start, "storage_path"):
        start_kwargs.setdefault("storage_path", storage_dir)

    window = webview.create_window(APP_NAME, target, **window_kwargs)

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

    webview.start(**start_kwargs)


if __name__ == "__main__":
    sys.exit(main())
