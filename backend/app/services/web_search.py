"""Ultra-fast live web lookup for the voice agent (< 1 second).

Uses DuckDuckGo's lightweight HTML endpoint with a hard 0.85 s timeout and a
small in-process TTL cache. A failure never blocks the call: the agent simply
answers from its own knowledge and the company knowledge base.
"""
from __future__ import annotations

import asyncio
import html
import logging
import re
import time
from urllib.parse import parse_qs, unquote, urlparse

import httpx

log = logging.getLogger("aivoice.websearch")

SEARCH_TIMEOUT = 0.85
CACHE_TTL = 300.0
MAX_RESULTS = 4
_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)
_cache: dict[str, tuple[float, dict]] = {}

FACTUAL_MARKERS_RU = (
    "новост", "погод", "курс", "доллар", "евро", "валют", "закон", "компан",
    "что такое", "кто такой", "кто такая", "сколько стоит", "цена", "стоимость",
    "когда", "где", "почему", "как работает", "рейтинг", "отзыв",
)
FACTUAL_MARKERS_EN = (
    "news", "weather", "exchange rate", "dollar", "euro", "law", "company",
    "what is", "who is", "how much", "price", "when", "where", "why", "review",
)
_QUESTION_START = (
    "что", "кто", "где", "когда", "почему", "зачем", "как", "сколько", "какой", "какая",
    "what", "who", "where", "when", "why", "how", "how much", "which",
)


def is_factual_question(text: str, lang: str = "ru") -> bool:
    value = str(text or "").strip().lower()
    if not value:
        return False
    if "?" in value:
        return True
    markers = FACTUAL_MARKERS_EN if (lang or "ru").startswith("en") else FACTUAL_MARKERS_RU
    if any(marker in value for marker in markers):
        return True
    return any(value.startswith(start + " ") for start in _QUESTION_START)


def _clean(value: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", value or ""))).strip()


def _parse(body: str) -> list[dict[str, str]]:
    results: list[dict[str, str]] = []
    pattern = re.compile(
        r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>.*?'
        r'(?:<a[^>]+class="result__snippet"[^>]*>(.*?)</a>|<div[^>]+class="result__snippet"[^>]*>(.*?)</div>)',
        re.S | re.I,
    )
    for match in pattern.finditer(body):
        url, title, snippet_a, snippet_b = match.groups()
        if "uddg=" in url:
            try:
                url = unquote(parse_qs(urlparse(url).query).get("uddg", [url])[0])
            except Exception:  # noqa: BLE001
                pass
        item = {
            "title": _clean(title)[:160],
            "snippet": _clean(snippet_a or snippet_b or "")[:320],
            "url": url[:300],
        }
        if item["title"] and item["snippet"]:
            results.append(item)
        if len(results) >= MAX_RESULTS:
            break
    return results


def _parse_google(body: str) -> list[dict[str, str]]:
    results: list[dict[str, str]] = []
    seen: set[str] = set()
    pattern = re.compile(r'<a[^>]+href="(https?://[^"]+)"[^>]*>(.*?)</a>', re.S | re.I)
    for match in pattern.finditer(body):
        url, title_html = match.groups()
        if "google." in url or url in seen:
            continue
        title = _clean(title_html)
        if len(title) < 12:
            continue
        seen.add(url)
        results.append({"title": title[:160], "snippet": title[:280], "url": url[:300]})
        if len(results) >= MAX_RESULTS:
            break
    return results


async def _fetch_ddg(client: httpx.AsyncClient, query: str) -> list[dict[str, str]]:
    response = await client.get(
        "https://html.duckduckgo.com/html/", params={"q": query, "kl": "ru-ru"}
    )
    if response.status_code != 200:
        return []
    return _parse(response.text)


async def _fetch_google(client: httpx.AsyncClient, query: str) -> list[dict[str, str]]:
    response = await client.get(
        "https://www.google.com/search", params={"q": query, "num": 6, "hl": "ru"}
    )
    if response.status_code != 200:
        return []
    return _parse_google(response.text)


async def search(query: str, timeout: float = SEARCH_TIMEOUT) -> dict:
    """Return {ok, query, latency_ms, results}. Never raises.

    DuckDuckGo HTML and Google are queried in parallel under one hard budget:
    whichever answers first with usable snippets wins.
    """
    value = re.sub(r"\s+", " ", str(query or "")).strip()[:300]
    started = time.monotonic()
    if not value:
        return {"ok": False, "query": "", "latency_ms": 0, "results": []}
    cached = _cache.get(value.lower())
    if cached and time.monotonic() - cached[0] < CACHE_TTL:
        return {**cached[1], "cached": True}

    async def _run() -> list[dict[str, str]]:
        async with httpx.AsyncClient(
            timeout=timeout,
            follow_redirects=True,
            headers={"User-Agent": _UA, "Accept-Language": "ru-RU,ru;q=0.9,en;q=0.8"},
        ) as client:
            tasks = [
                _fetch_ddg(client, value),
                _fetch_google(client, value),
            ]
            batches = await asyncio.gather(*tasks, return_exceptions=True)
            for results in batches:
                if isinstance(results, list) and results:
                    return results
            return []

    try:
        results = await asyncio.wait_for(_run(), timeout=timeout + 0.05)
    except (asyncio.TimeoutError, httpx.HTTPError, Exception) as exc:  # noqa: BLE001
        log.info("web search unavailable in %.0f ms: %s", (time.monotonic() - started) * 1000, type(exc).__name__)
        results = []
    payload = {
        "ok": bool(results),
        "query": value,
        "latency_ms": int((time.monotonic() - started) * 1000),
        "results": results,
    }
    if results:
        _cache[value.lower()] = (time.monotonic(), payload)
        if len(_cache) > 500:
            oldest = min(_cache, key=lambda key: _cache[key][0])
            _cache.pop(oldest, None)
    return payload


def context_block(data: dict, lang: str = "ru") -> str:
    results = data.get("results") or [] if isinstance(data, dict) else []
    if not results:
        return ""
    lines = []
    for index, item in enumerate(results[:4], 1):
        lines.append(f"{index}. {item['title']}: {item['snippet']}")
    header = (
        "FRESH WEB RESULTS (use them, stay conversational, do not read URLs):\n"
        if (lang or "ru").startswith("en")
        else "СВЕЖИЕ ДАННЫЕ ИЗ ИНТЕРНЕТА (используй их, говори разговорно, не читай ссылки):\n"
    )
    return header + "\n".join(lines)
