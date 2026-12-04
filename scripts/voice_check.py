"""AI.Voice — neural voice (edge-tts) live check against the running server."""
from __future__ import annotations

import sys
import time
from pathlib import Path

import httpx

BASE = "http://127.0.0.1:8000"
OUT = Path(__file__).resolve().parent.parent / "docs" / "audio"
OUT.mkdir(parents=True, exist_ok=True)
TEXT = "Здравствуйте! Это AI.Voice. Смотрите, я звоню вашим клиентам и закрываю сделки круглосуточно."


def main() -> int:
    with httpx.Client(base_url=BASE, timeout=60) as client:
        health = client.get("/api/health").json()
        print("HEALTH:", health)

        voices = client.get("/api/voice/voices").json()
        names = [voice["id"] for voice in voices["voices"]]
        print("VOICES:", names, "ENGINE:", voices["engine"])
        if "ru-RU-DmitryNeural" not in names or "ru-RU-SvetlanaNeural" not in names:
            print("FAIL: expected Russian neural voices")
            return 1

        for voice, rate, pitch in (
            ("dmitry", "+6%", "-2Hz"),
            ("svetlana", "+4%", "+4Hz"),
        ):
            started = time.time()
            response = client.post(
                "/api/voice/tts",
                json={"text": TEXT, "voice": voice, "rate": rate, "pitch": pitch},
            )
            elapsed = time.time() - started
            ctype = response.headers.get("content-type", "")
            print(
                f"TTS {voice}: status={response.status_code} type={ctype} "
                f"bytes={len(response.content)} elapsed={elapsed:.2f}s "
                f"voice={response.headers.get('x-voice')}"
            )
            if response.status_code != 200 or not ctype.startswith("audio/mpeg") or len(response.content) < 4000:
                print("FAIL: tts did not return a playable mp3")
                return 1
            target = OUT / f"voiceai-{voice}.mp3"
            with open(target, "wb") as fh:
                fh.write(response.content)
            print("SAVED:", target)

        # Same phrase twice should hit the in-process cache.
        started = time.time()
        again = client.post("/api/voice/tts", json={"text": TEXT, "voice": "dmitry", "rate": "+6%", "pitch": "-2Hz"})
        print(
            "TTS cache:",
            again.status_code,
            "cached=" + str(again.headers.get("x-voice-cached")),
            f"{time.time() - started:.2f}s",
        )

        preview = client.get("/api/voice/preview")
        print("PREVIEW:", preview.status_code, len(preview.content), "bytes")

        empty = client.post("/api/voice/tts", json={"text": "   "})
        print("EMPTY TEXT:", empty.status_code, "(expect 422)")
        if empty.status_code != 422:
            print("FAIL: empty text must be rejected")
            return 1

    print("VOICE CHECK OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
