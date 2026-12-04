"""Add Android permissions required by the AI.Voice voice demo."""
from __future__ import annotations

from pathlib import Path

MANIFEST = Path(__file__).resolve().parent.parent / "android" / "app" / "src" / "main" / "AndroidManifest.xml"

PERMISSIONS = (
    '<uses-permission android:name="android.permission.INTERNET" />',
    '<uses-permission android:name="android.permission.RECORD_AUDIO" />',
    '<uses-permission android:name="android.permission.MODIFY_AUDIO_SETTINGS" />',
    '<uses-permission android:name="android.permission.ACCESS_NETWORK_STATE" />',
)


def main() -> None:
    if not MANIFEST.is_file():
        raise SystemExit(f"AndroidManifest not found: {MANIFEST}")
    text = MANIFEST.read_text(encoding="utf-8")
    application_at = text.find("<application")
    if application_at < 0:
        raise SystemExit("No <application> tag in AndroidManifest")
    missing = [permission for permission in PERMISSIONS if permission not in text]
    if missing:
        block = "\n    ".join(missing) + "\n\n    "
        text = text[:application_at] + block + text[application_at:]
        MANIFEST.write_text(text, encoding="utf-8")
    print("patched", MANIFEST, "added", len(missing))


if __name__ == "__main__":
    main()
