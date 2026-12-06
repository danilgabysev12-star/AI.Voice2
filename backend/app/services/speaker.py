"""Live speaker direction: delivery presets, breathing markup, stress fixes.

The dry, flat voice of a classic TTS is not a voice problem — it is a *script*
problem. This module gives the product the same three layers a top YouTube
voice-over uses:

1. **A delivery profile** (``live`` / ``manager`` / ``clone``) translated into
   the Polza ``instructions`` prompt plus fallback ``rate`` / ``pitch`` /
   ``speed`` values.
2. **Breathing markup** — natural ``...`` pauses after greetings, before
   discourse markers and inside long clauses.
3. **Russian stress and bureaubabble repair** — ``звонит`` → ``звонИт``,
   ``договор`` → ``договОр``, ``в настоящее время`` → ``сейчас``.

Everything here is lightweight: stdlib ``wave`` + optional ``mutagen`` for the
reference sample, no PyTorch / torchaudio / neural networks, so the Render
instance keeps its 512 MB budget.
"""
from __future__ import annotations

import json
import logging
import math
import re
import shutil
import struct
import subprocess
import tempfile
import wave
from pathlib import Path

from ..config import settings

log = logging.getLogger("voiceai.speaker")

STYLE_LIVE = "live"
STYLE_MANAGER = "manager"
STYLE_CLONE = "clone"
DEFAULT_STYLE = STYLE_LIVE
STYLE_KEYS: tuple[str, ...] = (STYLE_LIVE, STYLE_MANAGER, STYLE_CLONE)

# --------------------------------------------------------------------------- #
# Delivery presets
# --------------------------------------------------------------------------- #
STYLES: dict[str, dict[str, object]] = {
    STYLE_LIVE: {
        "key": STYLE_LIVE,
        "label": "🎙 Живой разговорный (как в YouTube-роликах)",
        "short": "Живой разговорный",
        "description": (
            "Тёплый темп, микропаузы перед ключевыми словами, дружелюбная "
            "интонация живого диктора разговорного жанра."
        ),
        "rate": "+4%",
        "pitch": "+0Hz",
        "speed": 1.02,
        "instructions": {
            "ru": (
                "Ты — живой русский диктор разговорного жанра, как в топовых "
                "YouTube-роликах. Говори тепло, дружелюбно и с лёгкой улыбкой, "
                "будто рассказываешь это одному человеку по телефону. Держи "
                "естественный средний темп, делай короткие микропаузы перед "
                "ключевыми словами и после вопросов, не читай по бумажке и не "
                "растягивай гласные. Интонация живая: лёгкий подъём в начале "
                "фразы, мягкое падение к концу. Не пафос, не рекламный крик, "
                "не диктор телевидения — обычная человеческая речь. Слоги с "
                "заглавной гласной произноси с ударением на этой гласной."
            ),
            "en": (
                "You are a warm conversational narrator from a top YouTube "
                "video. Speak like a friendly person on a call: natural pace, "
                "short micro-pauses before key words and after questions, a "
                "gentle smile in the voice, no announcer drama, no shouting."
            ),
        },
    },
    STYLE_MANAGER: {
        "key": STYLE_MANAGER,
        "label": "📞 Уверенный менеджер (телефонный звонок)",
        "short": "Уверенный менеджер",
        "description": (
            "Чёткая дикция, спокойный деловой тон без пафоса, ровный темп "
            "телефонного разговора."
        ),
        "rate": "+0%",
        "pitch": "-2Hz",
        "speed": 0.98,
        "instructions": {
            "ru": (
                "Ты — уверенный, спокойный менеджер на телефонном звонке. "
                "Говори чётко и разборчиво, ровным деловым темпом, без пафоса "
                "и без крика. Тон доброжелательный, но собранный: короткие "
                "паузы после вопросов, лёгкое ударение на цифрах и названиях "
                "услуг. Не таратори, не растягивай слова, не изображай "
                "радиоведущего — это живой деловой разговор. Слоги с "
                "заглавной гласной произноси с ударением на этой гласной."
            ),
            "en": (
                "You are a calm, confident sales manager on a phone call. "
                "Clear diction, steady business pace, friendly but composed, "
                "short pauses after questions, no hype and no shouting."
            ),
        },
    },
    STYLE_CLONE: {
        "key": STYLE_CLONE,
        "label": "🎧 Клонированный образец диктора",
        "short": "Клонированный образец",
        "description": (
            "Подстраивает темп, тон и манеру под загруженный образец голоса "
            "диктора (анализ темпа и высоты тона без тяжёлых нейросетей)."
        ),
        "rate": "+0%",
        "pitch": "+0Hz",
        "speed": 1.0,
        "instructions": {
            "ru": (
                "Ты повторяешь манеру диктора из загруженного образца: тот же "
                "темп, та же высота тона, та же мягкость или собранность. "
                "Говори живо и естественно, с паузами там, где их делает "
                "человек. Слоги с заглавной гласной произноси с ударением."
            ),
            "en": (
                "Match the delivery of the uploaded reference speaker: same "
                "pace, same pitch range, same level of warmth. Natural, human, "
                "with real pauses."
            ),
        },
    },
}


def normalize_style(value: str | None) -> str:
    token = str(value or "").strip().lower()
    return token if token in STYLES else DEFAULT_STYLE


def style_catalog(profile: dict | None = None) -> list[dict[str, object]]:
    """Public preset list for the interface (no secrets, no prompts)."""
    current = normalize_style((profile or {}).get("style"))
    rows: list[dict[str, object]] = []
    for key in STYLE_KEYS:
        style = STYLES[key]
        rows.append(
            {
                "key": key,
                "label": style["label"],
                "short": style["short"],
                "description": style["description"],
                "rate": style["rate"],
                "pitch": style["pitch"],
                "speed": style["speed"],
                "active": key == current,
                "requires_sample": key == STYLE_CLONE,
            }
        )
    return rows


def _profile_instruction(profile: dict | None, lang: str) -> str:
    """Human-readable summary of the measured reference for the TTS prompt."""
    if not profile:
        return ""
    analysis = profile.get("analysis") or {}
    if not isinstance(analysis, dict) or not analysis:
        return ""
    tempo = analysis.get("tempo_wpm")
    pitch = analysis.get("pitch_hz")
    duration = analysis.get("duration_sec")
    parts: list[str] = []
    if tempo:
        style_word = "спокойный" if float(tempo) < 135 else "подвижный" if float(tempo) > 170 else "средний"
        parts.append(f"темп речи образца ≈{int(float(tempo))} слов/мин ({style_word})")
    if pitch:
        parts.append(f"средняя высота тона ≈{int(float(pitch))} Гц")
    if duration:
        parts.append(f"длительность образца {float(duration):.1f} с")
    if not parts:
        return ""
    if lang == "en":
        return "Reference speaker: " + "; ".join(parts) + "."
    return (
        "Манеры образца диктора: " + "; ".join(parts) + ". "
        "Повтори этот темп и эту высоту тона, не копируя слова образца."
    )


def style_settings(style: str | None, lang: str = "ru", profile: dict | None = None) -> dict[str, object]:
    """Resolve a style (+ measured reference) into engine settings."""
    key = normalize_style(style)
    base = STYLES[key]
    wanted = "en" if str(lang or "ru").lower().startswith("en") else "ru"
    instructions = str((base["instructions"] or {}).get(wanted) or "")
    rate = str(base["rate"])
    pitch = str(base["pitch"])
    speed = float(base["speed"] or 1.0)
    if key == STYLE_CLONE and profile:
        rate = str(profile.get("rate") or rate)
        pitch = str(profile.get("pitch") or pitch)
        speed = float(profile.get("speed") or speed)
        custom = str(profile.get("instructions") or "").strip()
        if custom and custom not in instructions:
            instructions = f"{instructions} {custom}".strip()
    hint = _profile_instruction(profile if key == STYLE_CLONE else None, wanted)
    if hint and hint not in instructions:
        instructions = f"{instructions} {hint}".strip()
    return {
        "key": key,
        "label": base["short"],
        "rate": rate,
        "pitch": pitch,
        "speed": max(0.9, min(1.15, speed)),
        "instructions": instructions[:4000],
    }


# --------------------------------------------------------------------------- #
# Russian stress dictionary (the mistakes a dry script really makes)
# --------------------------------------------------------------------------- #
STRESS_WORDS: dict[str, str] = {
    "звонит": "звонИт",
    "звонят": "звонЯт",
    "позвонит": "позвонИт",
    "позвонишь": "позвонИшь",
    "созвонимся": "созвонИмся",
    "договор": "договОр",
    "договоры": "договОры",
    "договоров": "договОров",
    "квартал": "квартАл",
    "кварталы": "квартАлы",
    "облегчить": "облегчИть",
    "облегчит": "облегчИт",
    "стоимость": "стОимость",
    "стоимостей": "стОимостей",
    "каталог": "каталОг",
    "красивее": "красИвее",
    "жалюзи": "жалюзИ",
    "свекла": "свЁкла",
    "торты": "тОрты",
    "банты": "бАнты",
    "шарфы": "шАрфы",
    "портфель": "портфЕль",
    "цемент": "цемЕнт",
    "центнер": "цЕнтнер",
    "хозяева": "хозЯева",
    "средства": "срЕдства",
    "документ": "докумЕнт",
    "документы": "докумЕнты",
    "обеспечение": "обеспЕчение",
    "ходатайство": "ходАтайство",
    "феномен": "фенОмен",
    "эксперт": "экспЕрт",
    "эксперты": "экспЕрты",
    "диспансер": "диспансЕр",
    "некролог": "некролОг",
    "алкоголь": "алкогОль",
    "аэропорты": "аэропОрты",
    "бухгалтеров": "бухгАлтеров",
    "гражданство": "граждАнство",
    "дефис": "дефИс",
    "диалог": "диалОг",
    "досуг": "досУг",
    "значимость": "знАчимость",
    "иконопись": "иконопИсь",
    "инсульт": "инсУльт",
    "искра": "Искра",
    "камбала": "кАмбала",
    "клала": "клАла",
    "клеить": "клЕить",
    "кредит": "кредИт",
    "ломота": "ломОта",
    "мусоропровод": "мусоропровОд",
    "намерение": "намЕрение",
    "начать": "начАть",
    "недуг": "недУг",
    "подростковый": "подрОстковый",
    "положить": "положИть",
    "поняла": "понялА",
    "премировать": "премировАть",
    "прибыль": "прИбыль",
    "приняли": "прИняли",
    "свободнее": "свободнЕе",
    "столяр": "столЯр",
    "таможня": "тамОжня",
    "уведомить": "уведОмить",
    "усугубить": "усугубИть",
    "щавель": "щавЕль",
}

# Dry officialese -> live spoken Russian. Case-insensitive, longest first.
BUREAUCRATESE: tuple[tuple[str, str], ...] = (
    ("в связи с тем, что", "потому что"),
    ("в соответствии с", "по"),
    ("принимая во внимание", "учитывая"),
    ("в настоящее время", "сейчас"),
    ("на сегодняшний день", "сегодня"),
    ("в целях", "чтобы"),
    ("осуществляет", "делает"),
    ("осуществлять", "делать"),
    ("осуществляется", "идёт"),
    ("осуществляются", "идут"),
    ("предоставляем", "даём"),
    ("предоставляет", "даёт"),
    ("уведомляем вас", "сообщаю"),
    ("информируем вас", "сообщаю"),
    ("является", "это"),
    ("являются", "это"),
    ("данный", "этот"),
    ("данная", "эта"),
    ("данные", "эти"),
    ("необходимо", "нужно"),
    ("необходимый", "нужный"),
    ("вышеуказанный", "этот"),
    ("нижеследующий", "следующий"),
    ("резюмируя вышесказанное", "короче"),
    ("в рамках", "по"),
    ("посредством", "через"),
    ("ввиду", "из-за"),
    ("однако", "но"),
    ("таким образом", "значит"),
)

_STRESS_REPLACEMENTS: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (
        re.compile(
            rf"(?<![А-Яа-яЁёA-Za-z]){re.escape(wrong)}(?![А-Яа-яЁёA-Za-z])",
            re.IGNORECASE,
        ),
        right,
    )
    for wrong, right in STRESS_WORDS.items()
)


def _match_case(marked: str, original: str) -> str:
    if not original:
        return marked
    if original.isupper() and len(original) > 1:
        return marked.upper()
    if original[0].isupper():
        return marked[0].upper() + marked[1:]
    return marked


def fix_stress(text: str) -> tuple[str, list[dict[str, str]]]:
    """Uppercase the stressed vowel in the words Russians mispronounce."""
    value = str(text or "")
    changes: list[dict[str, str]] = []
    for pattern, right in _STRESS_REPLACEMENTS:
        def _replace(match: re.Match[str], right: str = right) -> str:
            original = match.group(0)
            # A capital beyond the first letter is the author's own stress mark.
            if original[1:] != original[1:].lower():
                return original
            marked = _match_case(right, original)
            if marked != original:
                changes.append({"from": original, "to": marked})
            return marked

        value = pattern.sub(_replace, value)
    return value, changes


_BUREAU_RE = re.compile(
    r"(?<![А-Яа-яЁёA-Za-z])(?P<phrase>"
    + "|".join(re.escape(src) for src, _ in sorted(BUREAUCRATESE, key=lambda item: -len(item[0])))
    + r")(?![А-Яа-яЁёA-Za-z])",
    re.IGNORECASE,
)


def live_wording(text: str) -> tuple[str, list[dict[str, str]]]:
    """Swap канцелярит for the way a person actually speaks."""
    changes: list[dict[str, str]] = []
    table = {src.lower(): dst for src, dst in BUREAUCRATESE}

    def _sub(match: re.Match[str]) -> str:
        original = match.group(0)
        target = table.get(original.lower(), original)
        if target.lower() == original.lower():
            return original
        changes.append({"from": original, "to": target})
        return _match_case(target, original)

    return _BUREAU_RE.sub(_sub, str(text or "")), changes


# --------------------------------------------------------------------------- #
# Breathing markup
# --------------------------------------------------------------------------- #
_PAUSE = "..."
_DISCOURSE = (
    "смотрите",
    "кстати",
    "честно говоря",
    "если честно",
    "в общем",
    "во-первых",
    "во-вторых",
    "представьте",
    "знаете",
    "на самом деле",
    "по сути",
    "итак",
    "теперь",
    "далее",
    "слушайте",
    "короче",
    "в итоге",
)
_DISCOURSE_RE = re.compile(
    r"(^|[.!?]\s+|,\s+)(" + "|".join(re.escape(item) for item in _DISCOURSE) + r")(?=[\s,])",
    re.IGNORECASE,
)
_GREETING_RE = re.compile(
    r"^((?:здравствуйте|добрый день|добрый вечер|доброе утро|привет|алло|hello|hi)[!,.]?)",
    re.IGNORECASE,
)
_SENTENCE_RE = re.compile(r"[^.!?]+[.!?]*")
_WORD_RE = re.compile(r"[А-Яа-яЁёA-Za-z0-9]+")


def _split_long_sentence(sentence: str, limit_words: int = 16) -> str:
    words = _WORD_RE.findall(sentence)
    if len(words) <= limit_words:
        return sentence
    commas = [m.start() for m in re.finditer(r",\s", sentence)]
    if not commas:
        return sentence
    middle = len(sentence) / 2
    cut = min(commas, key=lambda pos: abs(pos - middle))
    return f"{sentence[:cut]} {_PAUSE} {sentence[cut + 1:].lstrip()}"


def add_breath_pauses(text: str, lang: str = "ru") -> tuple[str, int]:
    """Insert natural ``...`` breaths the way a live narrator places them."""
    if not str(text or "").strip():
        return "", 0
    value = re.sub(r"\s+", " ", str(text)).strip()
    value = re.sub(r"\.{3,}", _PAUSE, value)
    before = value.count(_PAUSE)

    # A breath between finished sentences.
    value = re.sub(r"([.!?])\s+(?=[А-ЯЁA-Z0-9])", rf"\1 {_PAUSE} ", value)

    # A breath after the greeting, before the first real idea.
    value = _GREETING_RE.sub(rf"\1 {_PAUSE} ", value)

    # A breath before each live discourse marker.
    value = _DISCOURSE_RE.sub(rf"\1\2 {_PAUSE} ", value)

    # Long clauses get one breath in the middle.
    parts = [part for part in _SENTENCE_RE.findall(value) if part is not None]
    rebuilt: list[str] = []
    for part in parts:
        rebuilt.append(_split_long_sentence(part))
    value = "".join(rebuilt) if rebuilt else value

    # Tidy: no double punctuation, no breath glued to a comma.
    value = re.sub(r"\s*,\s*\.\.\.", ", ...", value)
    value = re.sub(r"\.\.\.\s*,", "...", value)
    value = re.sub(r"([.!?])\s*\.\.\.", r"\1 ...", value)
    value = re.sub(r"\.\.\.\s*\.\.\.", _PAUSE, value)
    value = re.sub(r"\s{2,}", " ", value)
    value = re.sub(r"\s+([!?])", r"\1", value)
    value = value.strip()
    return value, value.count(_PAUSE) - before


def humanize_rules(text: str, style: str = STYLE_LIVE, lang: str = "ru") -> dict[str, object]:
    """Deterministic live markup: works offline, no key, no network."""
    wanted = "en" if str(lang or "ru").lower().startswith("en") else "ru"
    value = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", str(text or "")).strip()
    stress_changes: list[dict[str, str]] = []
    wording_changes: list[dict[str, str]] = []
    if wanted == "ru":
        value, stress_changes = fix_stress(value)
        value, wording_changes = live_wording(value)
    value, breaths = add_breath_pauses(value, wanted)
    return {
        "text": value,
        "engine": "rules",
        "style": normalize_style(style),
        "stress": stress_changes,
        "wording": wording_changes,
        "breaths": max(0, breaths),
        "chars": len(value),
    }


# --------------------------------------------------------------------------- #
# LLM rewrite (light chat model, deterministic fallback above)
# --------------------------------------------------------------------------- #
_HUMANIZE_SYSTEM = """Ты — режиссёр живой устной речи для русского диктора.
Перепиши текст так, как его произнёс бы живой человек в YouTube-ролике или в
телефонном разговоре.

Правила:
1. Сохрани ВСЕ факты, цифры, названия, цены и смысл. Ничего не добавляй от себя.
2. Поставь естественные дыхательные паузы «...». Пауза — после приветствия,
   перед ключевыми словами, после вопросов и между смысловыми блоками.
   Не ставь больше одной паузы «...» на каждые 10 слов.
3. Исправь ударения в сложных русских словах, выделив ударную гласную
   заглавной буквой: звонИт, договОр, квартАл, облегчИть, стОимость,
   каталОг, красИвее. Заглавная ровно одна — на ударной гласной.
4. Замени канцелярит на живые разговорные связки: «в настоящее время» ->
   «сейчас», «осуществляется» -> «идёт», «является» -> «это».
5. Не используй markdown, списки, кавычки, эмодзи и пояснения.
6. Верни ТОЛЬКО готовый текст одной строкой, без приветствия и без «Вот текст».
"""

_HUMANIZE_STYLE_HINT = {
    STYLE_LIVE: "Подача: тёплый живой диктор, дружелюбно, с лёгкой улыбкой.",
    STYLE_MANAGER: "Подача: спокойный уверенный менеджер на звонке, чётко и по делу.",
    STYLE_CLONE: "Подача: повтори манеру диктора — ровный темп, естественные паузы.",
}


def _clean_llm_text(raw: str) -> str:
    value = str(raw or "").strip()
    # Strip a fenced block or a "Вот текст:" preamble if the model ignored us.
    value = re.sub(r"^```[a-zA-Z]*\s*|\s*```$", "", value, flags=re.MULTILINE).strip()
    value = re.sub(
        r"^(?:вот\s+(?:готовый\s+)?текст\s*:?|текст\s*:?|готово\s*:?)\s*",
        "",
        value,
        flags=re.IGNORECASE,
    )
    value = value.strip().strip('"').strip("«»").strip()
    return re.sub(r"\s+", " ", value).strip()


def _plausible(candidate: str, source: str) -> bool:
    """Reject an LLM answer that lost the meaning or ran away in length."""
    if not candidate or len(candidate) < 2:
        return False
    if len(candidate) > max(120, len(source) * 2.6):
        return False
    if len(candidate) < len(source) * 0.35:
        return False
    if any(token in candidate for token in ("{", "}", "```", "**", "###")):
        return False
    source_digits = re.findall(r"\d+", source)
    # Numbers may legitimately be re-spaced ("2990" -> "2 990"), so compare
    # against one digit-only blob: every original number must survive.
    candidate_blob = re.sub(r"\D", "", candidate)
    return all(number in candidate_blob for number in source_digits)


async def humanize_text(
    text: str,
    style: str = STYLE_LIVE,
    lang: str = "ru",
    *,
    use_llm: bool = True,
    auto_breath: bool = True,
) -> dict[str, object]:
    """Rewrite a dry script into live narrator markup.

    The rules engine always runs first, so the endpoint still works without a
    Polza key or when the model is down. The LLM result is accepted only when
    it passes a strict fact/format check; otherwise the rules result wins.
    """
    source = str(text or "").strip()
    style_key = normalize_style(style)
    rules = humanize_rules(source, style_key, lang)
    result = dict(rules)
    result["source_chars"] = len(source)

    wanted = "en" if str(lang or "ru").lower().startswith("en") else "ru"
    if not use_llm or wanted != "ru" or len(source) < 12 or not settings.polza_api_key:
        if not auto_breath and rules.get("text"):
            # Breath markup is the only part the checkbox can disable.
            value, stress = fix_stress(source)
            value, wording = live_wording(value)
            result.update(
                {
                    "text": value,
                    "stress": stress,
                    "wording": wording,
                    "breaths": 0,
                }
            )
        return result

    try:
        from . import model_router  # local import: keeps offline import light

        completion = await model_router.complete(
            [
                {"role": "system", "content": _HUMANIZE_SYSTEM},
                {
                    "role": "user",
                    "content": (
                        f"{_HUMANIZE_STYLE_HINT[style_key]}\n\n"
                        f"Текст для озвучки:\n{source}"
                    ),
                },
            ],
            temperature=0.35,
            max_tokens=min(1400, max(300, len(source))),
            timeout=25.0,
            reasoning="off",
        )
    except Exception as exc:  # noqa: BLE001 - the rules result is the fallback
        log.info("humanize llm unavailable (%s), rules used", type(exc).__name__)
        return result

    if completion is None:
        return result
    candidate = _clean_llm_text(completion.text)
    if not _plausible(candidate, source):
        log.info("humanize llm answer rejected, rules used")
        return result

    # Stress / wording safety net on top of the model answer.
    candidate, extra_stress = fix_stress(candidate)
    if not auto_breath:
        candidate = re.sub(r"\s*\.\.\.\s*", " ", candidate)
        candidate = re.sub(r"\s{2,}", " ", candidate).strip()
    result.update(
        {
            "text": candidate,
            "engine": "llm",
            "breaths": candidate.count(_PAUSE),
            "chars": len(candidate),
            "stress": extra_stress or rules.get("stress", []),
            "wording": rules.get("wording", []),
            "model": completion.model,
            "latency_ms": completion.latency_ms,
        }
    )
    return result


# --------------------------------------------------------------------------- #
# Reference speaker analysis (stdlib only, ~1 s of CPU per sample)
# --------------------------------------------------------------------------- #
MAX_REFERENCE_BYTES = 8 * 1024 * 1024
MIN_REFERENCE_SEC = 1.0
MAX_ANALYSIS_SEC = 60.0


def _ffmpeg_exe() -> str:
    try:
        import imageio_ffmpeg  # noqa: PLC0415 - optional dependency

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:  # noqa: BLE001 - fall back to PATH
        return shutil.which("ffmpeg") or ""


def _read_wav(path: Path) -> tuple[list[int], int]:
    with wave.open(str(path), "rb") as handle:
        channels = max(1, handle.getnchannels())
        width = handle.getsampwidth()
        rate = handle.getframerate()
        raw = handle.readframes(handle.getnframes())
    if width == 1:
        samples = [(value - 128) * 256 for value in raw]
    elif width == 2:
        samples = list(struct.unpack(f"<{len(raw) // 2}h", raw[: len(raw) // 2 * 2]))
    elif width == 3:
        samples = []
        for index in range(0, len(raw) - 2, 3):
            value = raw[index] | (raw[index + 1] << 8) | (raw[index + 2] << 16)
            if value & 0x800000:
                value -= 0x1000000
            samples.append(value >> 8)
    elif width == 4:
        values = struct.unpack(f"<{len(raw) // 4}i", raw[: len(raw) // 4 * 4])
        samples = [value >> 16 for value in values]
    else:
        raise ValueError("неподдерживаемая битность WAV")
    if channels > 1:
        samples = [
            sum(samples[index : index + channels]) // channels
            for index in range(0, len(samples) - channels + 1, channels)
        ]
    return samples, rate


def _decode_to_wav(source: Path) -> tuple[list[int], int, float, str]:
    """Return mono PCM, sample rate, duration, decoder label."""
    suffix = source.suffix.lower()
    duration = 0.0
    try:
        from mutagen import File as MutagenFile  # noqa: PLC0415

        info = MutagenFile(str(source))
        if info is not None and getattr(info, "info", None) is not None:
            duration = float(getattr(info.info, "length", 0.0) or 0.0)
    except Exception:  # noqa: BLE001 - duration is a nice-to-have
        duration = 0.0

    if suffix == ".wav":
        samples, rate = _read_wav(source)
        if not duration and rate:
            duration = len(samples) / rate
        return samples, rate, duration, "wave"

    exe = _ffmpeg_exe()
    if not exe:
        raise ValueError("Для MP3 нужен ffmpeg (или загрузите WAV)")
    with tempfile.TemporaryDirectory(prefix="dv-ref-") as tmp:
        target = Path(tmp) / "reference.wav"
        completed = subprocess.run(  # noqa: S603 - fixed executable, no shell
            [exe, "-y", "-i", str(source), "-ac", "1", "-ar", "16000", "-f", "wav", str(target)],
            capture_output=True,
            timeout=90,
        )
        if completed.returncode != 0 or not target.exists():
            raise ValueError("Не удалось декодировать аудио")
        samples, rate = _read_wav(target)
    if not duration and rate:
        duration = len(samples) / rate
    return samples, rate, duration, "ffmpeg"


def _decimate(samples: list[int], rate: int, target: int = 8000) -> tuple[list[int], int]:
    if rate <= target:
        return samples, rate
    step = max(1, int(round(rate / target)))
    return samples[::step], int(rate / step)


def analyze_reference(path: Path) -> dict[str, object]:
    """Measure tempo, pitch and energy of a reference voice sample.

    Pure Python + ``wave`` + optional ``mutagen``/``ffmpeg``: no neural nets,
    no torch, a few megabytes of RAM. The result is a *relative* delivery
    profile (pace in words/min, median f0 in Hz), not a voice clone model.
    """
    samples, rate, duration, decoder = _decode_to_wav(path)
    if not samples or rate <= 0:
        raise ValueError("Пустой аудиофайл")
    max_samples = int(rate * MAX_ANALYSIS_SEC)
    if len(samples) > max_samples:
        samples = samples[:max_samples]
        duration = min(duration or MAX_ANALYSIS_SEC, MAX_ANALYSIS_SEC)
    if not duration:
        duration = len(samples) / rate
    if duration < MIN_REFERENCE_SEC:
        raise ValueError("Образец слишком короткий: нужно хотя бы 1,5 секунды речи")

    # Frame energy envelope (30 ms window, 15 ms hop).
    frame = max(64, int(rate * 0.03))
    hop = max(32, int(rate * 0.015))
    energies: list[float] = []
    for start in range(0, max(1, len(samples) - frame), hop):
        chunk = samples[start : start + frame]
        if not chunk:
            break
        total = 0
        for value in chunk:
            total += value * value
        energies.append(math.sqrt(total / len(chunk)))
    if not energies:
        raise ValueError("Не удалось прочитать аудио")
    # Light smoothing: one noisy frame must not become a fake syllable.
    energies = [
        (energies[max(0, index - 1)] + energies[index] + energies[min(len(energies) - 1, index + 1)]) / 3.0
        for index in range(len(energies))
    ]
    energies_sorted = sorted(energies)
    peak = energies_sorted[int(len(energies_sorted) * 0.95)] or max(energies_sorted[-1], 1.0)
    threshold = max(peak * 0.22, 100.0)
    voiced = [value >= threshold for value in energies]
    voiced_frames = sum(1 for flag in voiced if flag)
    if voiced_frames < 5:
        raise ValueError("В образце почти нет речи — запишите голос громче")
    speech_ratio = voiced_frames / len(voiced)
    speech_sec = max(0.4, voiced_frames * hop / rate)

    # Syllable nuclei: local energy maxima above the threshold with a refractory gap.
    min_gap_frames = max(2, int(0.14 * rate / hop))
    nuclei = 0
    last_peak = -min_gap_frames - 1
    for index in range(1, len(energies) - 1):
        if not voiced[index]:
            continue
        if energies[index] >= energies[index - 1] and energies[index] >= energies[index + 1]:
            if index - last_peak >= min_gap_frames:
                nuclei += 1
                last_peak = index
    if nuclei < 3:
        # Fall back to voiced onsets when the envelope is very flat.
        nuclei = max(3, sum(1 for index in range(1, len(voiced)) if voiced[index] and not voiced[index - 1]))
    syllables_per_sec = nuclei / speech_sec
    tempo_wpm = max(60.0, min(240.0, syllables_per_sec / 2.2 * 60.0))

    # Median f0 by autocorrelation on decimated audio (cheap and good enough).
    small, small_rate = _decimate(samples, rate, 8000)
    window = max(256, int(small_rate * 0.04))
    min_lag = max(16, int(small_rate / 350))
    max_lag = min(window - 1, int(small_rate / 70))
    pitches: list[float] = []
    step = max(1, len(small) // 80)
    for start in range(0, max(1, len(small) - window), step):
        chunk = small[start : start + window]
        energy = math.sqrt(sum(value * value for value in chunk) / len(chunk))
        if energy < max(peak * 0.5, 150):
            continue
        mean = sum(chunk) / len(chunk)
        centered = [value - mean for value in chunk]
        best_lag, best_score = 0, 0.0
        norm0 = sum(value * value for value in centered) or 1.0
        for lag in range(min_lag, max_lag + 1):
            score = 0.0
            limit = len(centered) - lag
            for index in range(0, limit, 2):  # every other sample: 2x faster
                score += centered[index] * centered[index + lag]
            score /= norm0
            if score > best_score:
                best_score, best_lag = score, lag
        if best_lag and best_score > 0.25:
            pitches.append(small_rate / best_lag)
    pitches.sort()
    pitch_hz = pitches[len(pitches) // 2] if pitches else 160.0
    pitch_hz = max(70.0, min(350.0, pitch_hz))

    rate_percent = int(round(max(-12.0, min(15.0, (tempo_wpm / 150.0 - 1.0) * 100.0))))
    pitch_offset = int(round(max(-12.0, min(12.0, (pitch_hz - 165.0) / 8.0))))
    speed = max(0.92, min(1.12, 150.0 / max(90.0, tempo_wpm)))
    return {
        "duration_sec": round(duration, 2),
        "sample_rate": int(rate),
        "decoder": decoder,
        "speech_ratio": round(speech_ratio, 3),
        "syllables_per_sec": round(syllables_per_sec, 2),
        "tempo_wpm": int(round(tempo_wpm)),
        "pitch_hz": int(round(pitch_hz)),
        "voiced_frames": voiced_frames,
        "frames": len(voiced),
        "rate": f"{rate_percent:+d}%",
        "pitch": f"{pitch_offset:+d}Hz",
        "speed": round(speed, 2),
    }


def profile_from_analysis(analysis: dict[str, object], style: str = STYLE_CLONE, lang: str = "ru") -> dict[str, object]:
    """Build the persisted reference profile (settings for the synthesizer)."""
    settings_row = style_settings(STYLE_CLONE, lang, {"analysis": analysis, "rate": analysis.get("rate"), "pitch": analysis.get("pitch"), "speed": analysis.get("speed")})
    return {
        "style": normalize_style(style),
        "rate": settings_row["rate"],
        "pitch": settings_row["pitch"],
        "speed": settings_row["speed"],
        "instructions": _profile_instruction({"analysis": analysis}, "ru"),
        "analysis": analysis,
    }


def profile_payload(row: dict | None) -> dict[str, object] | None:
    """Public JSON shape of the stored profile (no filesystem paths)."""
    if not row:
        return None
    analysis: dict[str, object] = {}
    try:
        parsed = json.loads(str(row.get("analysis_json") or "{}"))
        if isinstance(parsed, dict):
            analysis = parsed
    except (TypeError, ValueError):
        analysis = {}
    return {
        "style": normalize_style(str(row.get("style") or DEFAULT_STYLE)),
        "has_reference": bool(row.get("reference_path")),
        "reference_name": str(row.get("reference_name") or ""),
        "rate": str(row.get("rate") or ""),
        "pitch": str(row.get("pitch") or ""),
        "speed": float(row.get("speed") or 0),
        "instructions": str(row.get("instructions") or ""),
        "analysis": analysis,
        "clone_voice_id": str(row.get("clone_voice_id") or ""),
        "updated_at": str(row.get("updated_at") or ""),
    }


def profile_for_synthesis(row: dict | None) -> dict[str, object] | None:
    """The subset the TTS service needs, plus the parsed analysis."""
    payload = profile_payload(row)
    if not payload:
        return None
    return payload


def reference_dir(user_id: int) -> Path:
    path = settings.voice_reference_dir / f"user_{int(user_id)}"
    path.mkdir(parents=True, exist_ok=True)
    return path
