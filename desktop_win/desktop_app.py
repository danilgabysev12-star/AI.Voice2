"""AI.Voice desktop shell (pywebview + embedded FastAPI).

Build: build_exe.cmd -> dist/VoiceAI.exe
Cloud mode: set VOICEAI_APP_URL=https://your-api.example.com before launch/build.
Local mode: starts the bundled FastAPI backend on 127.0.0.1:8765.
"""
from __future__ import annotations

import os
import socket
import sys
import threading
import time
import urllib.request
from pathlib import Path

APP_NAME = "AI.Voice"
PORT = 8765
FROZEN = bool(getattr(sys, "frozen", False))
BASE = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
APP_DATA = Path(os.getenv("APPDATA") or Path.home()) / "VoiceAI"
APP_DATA.mkdir(parents=True, exist_ok=True)


def _free_port(start: int) -> int:
    for port in range(start, start + 20):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            if sock.connect_ex(("127.0.0.1", port)) != 0:
                return port
    return start


def _health(url: str) -> bool:
    try:
        with urllib.request.urlopen(f"{url}/api/health", timeout=1.5) as response:
            return response.status == 200
    except Exception:
        return False


def _start_backend(port: int) -> None:
    backend = BASE / "backend"
    if str(backend) not in sys.path:
        sys.path.insert(0, str(backend))
    os.environ.setdefault("DVOICE_ENV_FILE", str(APP_DATA / ".env"))
    os.environ.setdefault("DVOICE_DB_PATH", str(APP_DATA / "voiceai.sqlite3"))
    os.environ.setdefault("APP_ENV", "development")
    import uvicorn
    from app.main import app

    uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", access_log=False)
    ).run()


def main() -> None:
    cloud = (os.getenv("VOICEAI_APP_URL") or "").strip().rstrip("/")
    if cloud:
        target = cloud
    else:
        port = _free_port(PORT)
        threading.Thread(target=_start_backend, args=(port,), daemon=True).start()
        target = f"http://127.0.0.1:{port}"
        for _ in range(80):
            if _health(target):
                break
            time.sleep(0.25)

    import webview

    # Persistent WebView profile: without it pywebview runs in private mode and
    # localStorage (token, profile, templates, voice, phone list) is wiped on exit.
    storage_dir = os.path.join(os.path.expanduser("~"), ".aivoice_profile")
    try:
        os.makedirs(storage_dir, exist_ok=True)
    except OSError:
        storage_dir = str(APP_DATA)

    webview.create_window(
        APP_NAME,
        target,
        width=1280,
        height=860,
        min_size=(390, 640),
        background_color="#080A0F",
        text_select=True,
    )
    webview.start(private_mode=False, storage_path=storage_dir)


if __name__ == "__main__":
    main()
