"""AI.Voice desktop shell (embedded FastAPI, no GUI by default).

Build: build_exe.cmd -> dist/AI.Voice.exe
Portable USB mode: starts the bundled FastAPI backend on 127.0.0.1:8000 silently,
then opens the browser. Close the terminal to stop. No internet required.

Cloud mode: set VOICEAI_APP_URL=https://your-api.example.com before launch/build.
"""
from __future__ import annotations

import os
import socket
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

APP_NAME = "AI.Voice"
PORT = 8000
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


def _open_browser(target: str) -> None:
    """Wait a moment then open the browser so the backend is definitely ready."""
    time.sleep(1.5)
    try:
        webbrowser.open(target)
    except Exception:
        pass


def main() -> None:
    cloud = (os.getenv("VOICEAI_APP_URL") or "").strip().rstrip("/")
    if cloud:
        target = cloud
    else:
        port = _free_port(PORT)
        threading.Thread(target=_start_backend, args=(port,), daemon=True).start()
        target = f"http://127.0.0.1:{port}"
        print(f"\n  AI.Voice — http://127.0.0.1:{port}")
        print("  Close this window to stop.\n")
        for _ in range(100):
            if _health(target):
                break
            time.sleep(0.2)

    # Open the browser automatically for instant access on a foreign laptop.
    threading.Thread(target=_open_browser, args=(target,), daemon=True).start()

    # Keep the process alive so the backend stays running.
    try:
        while True:
            time.sleep(60)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
