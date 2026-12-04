"""AI.Voice — model balancer simulation (no network, no API key needed).

Verifies the routing contract of ``services.model_router``:
  * Round-Robin across the four models in auto mode
  * automatic fallback when a model errors
  * circuit breaker after three consecutive failures
  * explicit model selection is honoured
  * every call keeps its own stateless message list (no shared memory)
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

os.environ.setdefault("JWT_SECRET", "balancer-check-" + "x" * 50)
os.environ.setdefault("DVOICE_DB_PATH", str(ROOT.parent / ".tmp-pw" / "balancer.sqlite3"))

import httpx  # noqa: E402

from app.config import settings  # noqa: E402
from app.services import model_router  # noqa: E402

MODELS = [spec.id for spec in model_router.MODEL_POOL]
ANSWER = {"choices": [{"message": {"content": "Ответ AI.Voice"}}]}


def make_transport(failures: set[str], seen: list[str]) -> httpx.MockTransport:
    async def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content.decode("utf-8"))
        model = payload["model"]
        seen.append(model)
        if model in failures:
            return httpx.Response(503, json={"error": "overloaded"})
        await asyncio.sleep(0.01)
        return httpx.Response(200, json=ANSWER)

    return httpx.MockTransport(handler)


async def scenario(name: str, failures: set[str], *, rounds: int = 4, model: str | None = None) -> dict:
    object.__setattr__(settings, "polza_api_key", "test-key")
    seen: list[str] = []
    router = model_router.ModelRouter()
    router._client = httpx.AsyncClient(transport=make_transport(failures, seen))
    used: list[str] = []
    rejected: list[str] = []
    for index in range(rounds):
        result = await router.complete(
            [{"role": "user", "content": f"calm-{name}-{index}"}],
            model=model,
            max_tokens=32,
        )
        if result is None:
            print(f"FAIL {name}: no completion")
            return {}
        used.append(result.model)
        rejected.extend(item["model"] for item in result.rejected)
    await router.aclose()
    print(f"{name}: used={used} rejected={rejected}")
    return {"used": used, "rejected": rejected, "router": router, "seen": seen}


async def main() -> int:
    # 1. Round-Robin: four auto calls should touch all four models exactly once.
    rr = await scenario("round-robin", set())
    if sorted(rr["used"]) != sorted(MODELS):
        print("FAIL: round-robin did not spread across the pool")
        return 1

    # 2. Fallback: Gemini is down, others must answer.
    fb = await scenario("fallback", {MODELS[0]})
    if MODELS[0] in fb["used"] or len(fb["used"]) != 4:
        print("FAIL: fallback did not skip the failing model")
        return 1
    if any(model != MODELS[0] for model in fb["rejected"]):
        print("FAIL: unexpected rejections")
        return 1

    # 3. Circuit breaker: three failures open the circuit.
    object.__setattr__(settings, "polza_api_key", "test-key")
    seen: list[str] = []
    router = model_router.ModelRouter()
    router._client = httpx.AsyncClient(transport=make_transport({MODELS[0]}, seen))
    # request Gemini explicitly four times: three failures, then it is skipped
    for _ in range(4):
        result = await router.complete([{"role": "user", "content": "hi"}], model=MODELS[0])
        if result is None:
            print("FAIL: circuit scenario returned no answer")
            return 1
    status = {item["id"]: item for item in router.status()["models"]}
    print("CIRCUIT:", MODELS[0], status[MODELS[0]]["circuit_open"], "failures:", status[MODELS[0]]["failures"])
    if not status[MODELS[0]]["circuit_open"]:
        print("FAIL: circuit breaker did not open")
        return 1
    await router.aclose()

    # 4. Explicit model selection.
    explicit = await scenario("explicit", set(), rounds=1, model=MODELS[2])
    if explicit["used"] != [MODELS[2]]:
        print("FAIL: explicit model was not honoured")
        return 1

    # 5. Isolation: concurrent calls must keep their own payload.
    object.__setattr__(settings, "polza_api_key", "test-key")
    originals: list[str] = []

    async def isolated_handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content.decode("utf-8"))
        originals.append(payload["messages"][-1]["content"])
        await asyncio.sleep(0.02)
        return httpx.Response(200, json=ANSWER)

    router = model_router.ModelRouter()
    router._client = httpx.AsyncClient(transport=httpx.MockTransport(isolated_handler))
    await asyncio.gather(*[
        router.complete([{"role": "user", "content": f"call-{i}"}]) for i in range(50)
    ])
    await router.aclose()
    if sorted(originals) != sorted(f"call-{i}" for i in range(50)):
        print("FAIL: concurrent calls shared or lost messages")
        return 1
    print("ISOLATION: 50 parallel calls kept their own context")

    print("BALANCER CHECK OK")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
