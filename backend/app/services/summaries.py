"""Call outcome classification and AI summaries (one DeepSeek model)."""
from __future__ import annotations

import json
import logging

from ..config import settings
from . import model_router

log = logging.getLogger("aivoice.summaries")

OUTCOME_LABELS = {
    "lead": "Успешно — Лид",
    "callback": "Перезвонить",
    "refusal": "Отказ",
    "no_answer": "Недозвон",
}

_POSITIVE = (
    "давайте", "оформ", "подключ", "интересно", "беру", "согласен", "оплат",
    "счёт", "счет", "договор", "встреч", "присыла", "да, давай", "звучит",
)
_CALLBACK = ("перезвон", "позже", "завтра", "не сейчас", "подумаю", "после", "на неделе", "тороплюсь")
_REFUSAL = ("не надо", "неинтерес", "не интерес", "дорого", "отказ", "не звоните", "нет, спасибо", "не нужно")


def transcript_messages(raw: str | None) -> list[dict]:
    try:
        parsed = json.loads(raw or "[]")
    except ValueError:
        return []
    if not isinstance(parsed, list):
        return []
    return [item for item in parsed if isinstance(item, dict)]


def classify_outcome(transcript: list[dict]) -> str:
    """Deterministic label so the report never depends on the AI being online."""
    user_parts = [
        str(item.get("content") or "").lower()
        for item in transcript
        if item.get("role") == "user"
    ]
    if not user_parts:
        return "no_answer"
    text = " ".join(user_parts)
    if any(word in text for word in _REFUSAL):
        return "refusal"
    if any(word in text for word in _CALLBACK):
        return "callback"
    if any(word in text for word in _POSITIVE):
        return "lead"
    return "callback"


async def summarize_call(call: dict, transcript: list[dict]) -> str:
    """One or two sentences for the report; empty string when AI is offline."""
    dialog = "\n".join(
        f"{'Клиент' if item.get('role') == 'user' else 'AI.Voice'}: {str(item.get('content') or '')[:600]}"
        for item in transcript[-16:]
        if item.get("role") in {"user", "assistant"}
    )
    if not dialog.strip():
        return ""
    messages = [
        {
            "role": "system",
            "content": (
                "Ты — аналитик AI.Voice. Сделай краткое ИИ-резюме телефонного звонка "
                "на русском языке: ровно 1–2 предложения, только суть — что хотел клиент, "
                "чем закончился разговор и следующий шаг. Без воды, без списков и без канцелярита."
            ),
        },
        {
            "role": "user",
            "content": (
                f"Номер: {call.get('phone') or 'не указан'}. Длительность: "
                f"{int(call.get('duration_sec') or 0)} сек.\nДиалог:\n{dialog}"
            ),
        },
    ]
    try:
        result = await model_router.complete(
            messages,
            model=settings.polza_model,
            temperature=0.3,
            max_tokens=420,
            reasoning="off",
        )
    except Exception as exc:  # noqa: BLE001 - summary must never break the call end
        log.warning("summary failed: %s", type(exc).__name__)
        return ""
    if not result:
        return ""
    text = " ".join(result.text.split()).strip()
    return text[:700]
