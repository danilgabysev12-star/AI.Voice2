"""AI.Voice model layer — a single Polza AI chat model for every feature.

Design
------
* One main model: ``deepseek/deepseek-v4.1-flash-1017`` (Polza AI) is used for
  live dialogs, 24/7 support, call summaries and VIP generation. One model
  keeps answers consistent and token spend predictable.
* One shared ``httpx.AsyncClient`` with a large keep-alive pool, so parallel
  calls do not pay TCP/TLS setup and never block the event loop.
* Health-aware fallback: the model is retried once on a transient failure;
  if AI is unavailable the caller uses a deterministic Russian fallback, so
  the product stays demoable without a key.
* Requests are stateless: the conversation lives in the caller (per call id),
  so two simultaneous calls can never share memory.

Model (Polza AI, https://polza.ai/api/v1):
  deepseek/deepseek-v4.1-flash-1017 — main model for dialogs, support,
  summaries and the VIP studio.
"""
from __future__ import annotations

import asyncio
import itertools
import logging
import time
from dataclasses import dataclass, field
from typing import Any

import httpx

from ..config import settings

log = logging.getLogger("voiceai.models")

AUTO_MODEL = "auto"
CIRCUIT_FAILURES = 3
CIRCUIT_COOLDOWN = 30.0
MAX_ATTEMPTS = 4


@dataclass(frozen=True)
class ModelSpec:
    id: str
    label: str
    role: str
    latency_budget: float
    note: str

    @property
    def is_reasoning(self) -> bool:
        return "deepseek" in self.id


MODEL_POOL: tuple[ModelSpec, ...] = (
    ModelSpec(
        id="deepseek/deepseek-v4.1-flash-1017",
        label="DeepSeek V4.1 Flash",
        role="Основная модель",
        latency_budget=2.5,
        note="Единая модель AI.Voice: диалоги, поддержка 24/7, ИИ-резюме и VIP-генерация",
    ),
)

MODEL_BY_ID = {spec.id: spec for spec in MODEL_POOL}
MODEL_IDS = tuple(MODEL_BY_ID)
DEFAULT_MODEL = MODEL_POOL[0].id


@dataclass
class ModelHealth:
    calls: int = 0
    failures: int = 0
    consecutive_failures: int = 0
    latency_ewma_ms: float = 0.0
    last_latency_ms: int = 0
    last_error: str = ""
    last_used: float = 0.0
    open_until: float = 0.0

    def as_dict(self) -> dict[str, Any]:
        now = time.monotonic()
        return {
            "calls": self.calls,
            "failures": self.failures,
            "consecutive_failures": self.consecutive_failures,
            "latency_ewma_ms": int(self.latency_ewma_ms),
            "last_latency_ms": self.last_latency_ms,
            "last_error": self.last_error[:160],
            "circuit_open": self.open_until > now,
            "cooldown_left_sec": max(0, round(self.open_until - now)),
        }


@dataclass
class Completion:
    """One answered turn plus the routing telemetry needed by the UI."""

    text: str
    model: str
    model_label: str
    latency_ms: int
    attempts: int
    fallback_used: bool = False
    rejected: list[dict[str, Any]] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "model": self.model,
            "model_label": self.model_label,
            "latency_ms": self.latency_ms,
            "attempts": self.attempts,
            "fallback_used": self.fallback_used,
            "rejected": self.rejected,
        }


class ModelRouter:
    """Pool owner. A single instance lives for the whole application."""

    def __init__(self) -> None:
        self._rr = itertools.count()
        self._health: dict[str, ModelHealth] = {spec.id: ModelHealth() for spec in MODEL_POOL}
        self._client: httpx.AsyncClient | None = None
        self._client_lock = asyncio.Lock()
        self._inflight = 0
        self._peak_inflight = 0
        self._semaphore = asyncio.Semaphore(max(1, settings.max_concurrent_calls))

    # ------------------------------------------------------------------ client
    async def client(self) -> httpx.AsyncClient:
        if self._client is not None and not self._client.is_closed:
            return self._client
        async with self._client_lock:
            if self._client is None or self._client.is_closed:
                self._client = httpx.AsyncClient(
                    # Pool sized for 1 000+ parallel conversations.
                    limits=httpx.Limits(
                        max_connections=settings.model_pool_max_connections,
                        max_keepalive_connections=settings.model_pool_keepalive,
                        keepalive_expiry=45.0,
                    ),
                    timeout=httpx.Timeout(
                        settings.polza_timeout, connect=5.0, write=10.0, pool=15.0
                    ),
                    headers={
                        "Authorization": f"Bearer {settings.polza_api_key}",
                        "Content-Type": "application/json",
                        "Accept": "application/json",
                        "User-Agent": "VoiceAI/2.0 (+Polza router)",
                    },
                    follow_redirects=False,
                )
                log.info(
                    "polza pool ready: max_connections=%s keepalive=%s",
                    settings.model_pool_max_connections,
                    settings.model_pool_keepalive,
                )
        return self._client

    async def aclose(self) -> None:
        client, self._client = self._client, None
        if client is not None and not client.is_closed:
            await client.aclose()

    # ----------------------------------------------------------------- routing
    def _score(self, spec: ModelSpec) -> float:
        health = self._health[spec.id]
        if health.open_until > time.monotonic():
            return 1e9
        base = health.latency_ewma_ms / 1000 if health.latency_ewma_ms else spec.latency_budget
        return base + health.consecutive_failures * 0.6

    def _rotation(self, requested: str | None) -> list[ModelSpec]:
        """Build the attempt order: requested/round-robin first, then healthy backups."""
        healthy = [spec for spec in MODEL_POOL if self._health[spec.id].open_until <= time.monotonic()]
        if not healthy:  # everything tripped — retry the full pool rather than fail fast
            healthy = list(MODEL_POOL)

        if requested and requested != AUTO_MODEL:
            primary = MODEL_BY_ID.get(requested)
            if primary is None:
                raise ValueError("Неизвестная модель")
            rest = sorted(
                (spec for spec in MODEL_POOL if spec.id != primary.id), key=self._score
            )
            return [primary, *rest][:MAX_ATTEMPTS]

        start = next(self._rr) % len(healthy)
        rotated = healthy[start:] + healthy[:start]
        if len(rotated) < 2:
            return rotated
        # Keep the round-robin fairness but let a badly degraded model sink.
        head = rotated[:2]
        tail = sorted(rotated[2:], key=self._score)
        return [*head, *tail][:MAX_ATTEMPTS]

    def _mark_success(self, spec: ModelSpec, latency_ms: int) -> None:
        health = self._health[spec.id]
        health.calls += 1
        health.consecutive_failures = 0
        health.last_latency_ms = latency_ms
        health.last_used = time.time()
        health.latency_ewma_ms = (
            latency_ms if health.latency_ewma_ms == 0 else health.latency_ewma_ms * 0.7 + latency_ms * 0.3
        )
        if health.latency_ewma_ms > spec.latency_budget * 1000 * 2.5:
            log.warning("model %s degraded: %.0f ms", spec.id, health.latency_ewma_ms)

    def _mark_failure(self, spec: ModelSpec, reason: str) -> None:
        health = self._health[spec.id]
        health.calls += 1
        health.failures += 1
        health.consecutive_failures += 1
        health.last_error = reason
        health.last_used = time.time()
        if health.consecutive_failures >= CIRCUIT_FAILURES:
            health.open_until = time.monotonic() + CIRCUIT_COOLDOWN
            log.warning("model %s circuit open for %.0fs (%s)", spec.id, CIRCUIT_COOLDOWN, reason)

    # --------------------------------------------------------------- completion
    async def complete(
        self,
        messages: list[dict[str, str]],
        *,
        model: str | None = None,
        temperature: float = 0.6,
        max_tokens: int = 400,
        strict: bool = False,
        timeout: float | None = None,
        reasoning: str | None = None,
    ) -> Completion | None:
        """Return a routed answer, or None when AI is unavailable (caller falls back)."""
        if not settings.polza_api_key:
            return None
        requested = (model or AUTO_MODEL).strip()
        try:
            order = self._rotation(requested)
        except ValueError:
            return None
        if strict and requested in MODEL_BY_ID:
            order = [MODEL_BY_ID[requested]]

        url = f"{settings.polza_base_url}/chat/completions"
        rejected: list[dict[str, Any]] = []
        client = await self.client()

        for attempt, spec in enumerate(order, start=1):
            budget = float(timeout or min(settings.polza_timeout, max(6.0, spec.latency_budget * 4.5)))
            payload: dict[str, Any] = {
                "model": spec.id,
                "messages": messages,
                "temperature": temperature,
                "max_tokens": max_tokens,
            }
            if spec.is_reasoning:
                mode = (reasoning or settings.polza_reasoning or "minimal").strip().lower()
                if mode in {"off", "none", "disabled", "false"}:
                    # Polza/DeepSeek: explicit off keeps the whole token budget
                    # for the answer (essential for long VIP landing pages).
                    payload["reasoning"] = {"enabled": False}
                else:
                    payload["reasoning_effort"] = mode

            started = time.monotonic()
            try:
                async with self._semaphore:
                    self._inflight += 1
                    self._peak_inflight = max(self._peak_inflight, self._inflight)
                    try:
                        resp = await client.post(
                            url, json=payload, timeout=httpx.Timeout(budget, connect=5.0)
                        )
                    finally:
                        self._inflight -= 1
            except (httpx.TimeoutException, httpx.HTTPError) as exc:
                self._mark_failure(spec, type(exc).__name__)
                rejected.append({"model": spec.id, "reason": type(exc).__name__})
                continue
            except asyncio.CancelledError:
                raise

            latency_ms = int((time.monotonic() - started) * 1000)

            if resp.status_code in {400, 422} and "reasoning_effort" in payload:
                # Some Polza routes reject the reasoning hint: retry the same model cleanly.
                payload.pop("reasoning_effort", None)
                retry_started = time.monotonic()
                try:
                    async with self._semaphore:
                        self._inflight += 1
                        self._peak_inflight = max(self._peak_inflight, self._inflight)
                        try:
                            resp = await client.post(
                                url, json=payload, timeout=httpx.Timeout(budget, connect=5.0)
                            )
                        finally:
                            self._inflight -= 1
                except (httpx.TimeoutException, httpx.HTTPError) as exc:
                    self._mark_failure(spec, type(exc).__name__)
                    rejected.append({"model": spec.id, "reason": type(exc).__name__})
                    continue
                latency_ms = int((time.monotonic() - retry_started) * 1000)
            elif resp.status_code in {400, 422} and "reasoning" in payload:
                payload.pop("reasoning", None)
                retry_started = time.monotonic()
                try:
                    async with self._semaphore:
                        self._inflight += 1
                        self._peak_inflight = max(self._peak_inflight, self._inflight)
                        try:
                            resp = await client.post(
                                url, json=payload, timeout=httpx.Timeout(budget, connect=5.0)
                            )
                        finally:
                            self._inflight -= 1
                except (httpx.TimeoutException, httpx.HTTPError) as exc:
                    self._mark_failure(spec, type(exc).__name__)
                    rejected.append({"model": spec.id, "reason": type(exc).__name__})
                    continue
                latency_ms = int((time.monotonic() - retry_started) * 1000)

            if resp.status_code != 200:
                reason = f"http_{resp.status_code}"
                self._mark_failure(spec, reason)
                rejected.append({"model": spec.id, "reason": reason})
                continue

            try:
                data = resp.json()
                content = (data.get("choices") or [{}])[0].get("message", {}).get("content") or ""
            except (ValueError, KeyError, IndexError, AttributeError):
                self._mark_failure(spec, "bad_payload")
                rejected.append({"model": spec.id, "reason": "bad_payload"})
                continue

            text = str(content).strip()
            if not text:
                self._mark_failure(spec, "empty_answer")
                rejected.append({"model": spec.id, "reason": "empty_answer"})
                continue

            self._mark_success(spec, latency_ms)
            return Completion(
                text=text[:60000],
                model=spec.id,
                model_label=spec.label,
                latency_ms=latency_ms,
                attempts=attempt,
                fallback_used=requested not in {AUTO_MODEL, spec.id},
                rejected=rejected,
            )

        log.warning("all models failed: %s", [item["reason"] for item in rejected])
        return None

    # -------------------------------------------------------------------- status
    def status(self) -> dict[str, Any]:
        return {
            "ai_configured": bool(settings.polza_api_key),
            "auto_model": AUTO_MODEL,
            "default_model": DEFAULT_MODEL,
            "capacity": settings.max_concurrent_calls,
            "inflight": self._inflight,
            "peak_inflight": self._peak_inflight,
            "connections": {
                "max_connections": settings.model_pool_max_connections,
                "keepalive": settings.model_pool_keepalive,
            },
            "models": [
                {
                    "id": spec.id,
                    "label": spec.label,
                    "role": spec.role,
                    "note": spec.note,
                    "latency_budget_ms": int(spec.latency_budget * 1000),
                    **self._health[spec.id].as_dict(),
                }
                for spec in MODEL_POOL
            ],
        }

    def public_pool(self) -> dict[str, Any]:
        """Safe payload for the call-start selector (no provider secrets)."""
        return {
            "auto": {
                "id": AUTO_MODEL,
                "label": "Авто-балансировка (1000+ линий, макс. скорость)",
            },
            "models": [
                {
                    "id": spec.id,
                    "label": spec.label,
                    "role": spec.role,
                    "note": spec.note,
                    "latency_budget_ms": int(spec.latency_budget * 1000),
                }
                for spec in MODEL_POOL
            ],
            "capacity": settings.max_concurrent_calls,
        }


router = ModelRouter()


async def complete(
    messages: list[dict[str, str]],
    *,
    model: str | None = None,
    temperature: float = 0.6,
    max_tokens: int = 400,
    timeout: float | None = None,
    reasoning: str | None = None,
) -> Completion | None:
    return await router.complete(
        messages,
        model=model,
        temperature=temperature,
        max_tokens=max_tokens,
        timeout=timeout,
        reasoning=reasoning,
    )


async def chat(
    messages: list[dict[str, str]],
    *,
    model: str | None = None,
    temperature: float = 0.6,
    max_tokens: int = 400,
) -> str | None:
    """Backward-compatible text-only helper used by support / fallbacks."""
    result = await router.complete(
        messages,
        model=model,
        temperature=temperature,
        max_tokens=max_tokens,
        reasoning="off",
    )
    return result.text if result else None
