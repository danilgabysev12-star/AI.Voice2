"""Copy the PWA into mobile_android/www and point it at the cloud API."""
from __future__ import annotations

import argparse
import os
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT.parent / "client" / "web"
TARGET = ROOT / "www"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--api",
        default=os.getenv("CLOUD_API") or os.getenv("VOICEAI_API_URL") or "",
        help="HTTPS API base, e.g. https://aivoice-api.onrender.com",
    )
    args = parser.parse_args()
    api = (args.api or "").strip().rstrip("/")
    if not api:
        raise SystemExit("Set --api or VOICEAI_API_URL to your cloud backend (HTTPS).")
    if not api.startswith("https://"):
        raise SystemExit("Android build requires an HTTPS API base (cleartext is disabled).")

    if TARGET.exists():
        shutil.rmtree(TARGET)
    shutil.copytree(SOURCE, TARGET)
    (TARGET / "config.js").write_text(
        "window.VOICEAI_API = %r;\nwindow.DVOICE_API = window.VOICEAI_API;\n" % api,
        encoding="utf-8",
    )
    print("prepared", TARGET, "->", api)


if __name__ == "__main__":
    main()
