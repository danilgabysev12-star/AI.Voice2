"""English-only speech guard.

In the EN edition the platform must speak and answer *exclusively* in English.
The LLM prompt already forbids Cyrillic, but a user can paste Russian text into
the opening line, and the knowledge base may contain Russian fragments. Before
any English TTS request such text is translated to natural English: a cached
LLM translation first, and a deterministic transliteration if the model is
unavailable so the voice never reads Russian with a broken accent.
"""
from __future__ import annotations

import logging
import re

from ..config import settings
from . import model_router

log = logging.getLogger("aivoice.translate")

CYRILLIC_RE = re.compile(r"[А-Яа-яЁё]")
_CACHE_LIMIT = 256
_cache: dict[str, str] = {}

_TRANSLIT = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "yo",
    "ж": "zh", "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m",
    "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
    "ф": "f", "х": "kh", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "shch",
    "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
}

SYSTEM_PROMPT = (
    "You are a professional Russian-to-English interpreter for a sales call. "
    "Translate the user text into natural, spoken American English that keeps "
    "the original meaning, tone and names. Output ONLY the translation: no "
    "quotes, no notes, no Cyrillic characters, at most 120 words."
)


def has_cyrillic(text: str | None) -> bool:
    return bool(CYRILLIC_RE.search(str(text or "")))


def _transliterate(text: str) -> str:
    out = []
    for char in text:
        lower = char.lower()
        mapped = _TRANSLIT.get(lower)
        if mapped is None:
            out.append(char)
            continue
        if char.isupper():
            mapped = mapped.capitalize() if len(mapped) > 1 else mapped.upper()
        out.append(mapped)
    return re.sub(r"\s+", " ", "".join(out)).strip()


def _remember(key: str, value: str) -> str:
    if len(_cache) >= _CACHE_LIMIT:
        _cache.pop(next(iter(_cache)))
    _cache[key] = value
    return value


async def to_english(text: str | None, *, timeout: float = 8.0) -> str:
    """Return English text; Russian fragments are translated before speaking."""
    raw = str(text or "").strip()
    if not raw or not has_cyrillic(raw):
        return raw
    cached = _cache.get(raw)
    if cached:
        return cached
    translated = ""
    if settings.polza_api_key:
        try:
            result = await model_router.complete(
                [
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": raw[:1200]},
                ],
                model=settings.polza_model,
                temperature=0.2,
                max_tokens=500,
                reasoning="off",
                timeout=timeout,
            )
            translated = (result.text or "").strip() if result else ""
        except Exception as exc:  # noqa: BLE001 - TTS must survive a provider outage
            log.warning("EN translation failed: %s", type(exc).__name__)
            translated = ""
    if not translated or has_cyrillic(translated):
        translated = _transliterate(raw)
    return _remember(raw, translated)
