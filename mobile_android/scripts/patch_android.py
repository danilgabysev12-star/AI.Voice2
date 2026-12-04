"""Harden the generated AndroidManifest for the AI.Voice cloud build.

Only three permissions stay: INTERNET, RECORD_AUDIO and MODIFY_AUDIO_SETTINGS.
Any other generated permission is removed, and the <application> tag is forced
to `android:usesCleartextTraffic="false"` so the WebView can only load the
strict HTTPS backend (https://aivoice-api.onrender.com).
"""
from __future__ import annotations

import re
from pathlib import Path

MANIFEST = Path(__file__).resolve().parent.parent / "android" / "app" / "src" / "main" / "AndroidManifest.xml"

ALLOWED_PERMISSIONS = (
    "android.permission.INTERNET",
    "android.permission.RECORD_AUDIO",
    "android.permission.MODIFY_AUDIO_SETTINGS",
)
PERMISSION_BLOCK = "\n    ".join(
    f'<uses-permission android:name="{name}" />' for name in ALLOWED_PERMISSIONS
) + "\n\n    "

PERMISSION_RE = re.compile(r"[ \t]*<uses-permission\b[^>]*/>\s*\n?")
APPLICATION_RE = re.compile(r"<application\b[^>]*>", re.DOTALL)
CLEARTEXT_RE = re.compile(r'\s+android:usesCleartextTraffic="[^"]*"')


def main() -> None:
    if not MANIFEST.is_file():
        raise SystemExit(f"AndroidManifest not found: {MANIFEST}")
    text = MANIFEST.read_text(encoding="utf-8")

    # 1. Drop every generated permission, then insert the strict allow-list once.
    text = PERMISSION_RE.sub("", text)
    application_at = text.find("<application")
    if application_at < 0:
        raise SystemExit("No <application> tag in AndroidManifest")
    text = text[:application_at] + PERMISSION_BLOCK + text[application_at:]

    # 2. Force cleartext HTTP off on the <application> element.
    match = APPLICATION_RE.search(text)
    if not match:
        raise SystemExit("No <application> tag in AndroidManifest")
    tag = match.group(0)
    if CLEARTEXT_RE.search(tag):
        tag = CLEARTEXT_RE.sub(' android:usesCleartextTraffic="false"', tag)
    else:
        tag = tag[:-1].rstrip() + ' android:usesCleartextTraffic="false">'
    text = text[:match.start()] + tag + text[match.end():]

    MANIFEST.write_text(text, encoding="utf-8")
    print("patched", MANIFEST, "permissions:", ", ".join(ALLOWED_PERMISSIONS))


if __name__ == "__main__":
    main()
