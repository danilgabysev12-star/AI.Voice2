"""AI calls: multi-line browser voice sessions and SIP gateway mode.

Every call is an isolated async context: a per-call lock serialises its own
turns, its transcript lives only in its own row, and the daily call limit plus
the number of simultaneous lines come from the active tariff and are enforced
server-side. Trial limits are enforced atomically (one claim per phone/device).
"""
from __future__ import annotations

import asyncio
import json
import logging
from datetime import UTC, datetime, timedelta
from math import ceil

import aiosqlite
from fastapi import APIRouter, Body, Depends, Header, HTTPException, Request, status

from ..catalog import (
    CALL_SYSTEM_PROMPT,
    DEFAULT_OPENING,
    DEFAULT_SCRIPT_A,
    DEFAULT_SCRIPT_A_EN,
    DEFAULT_SCRIPT_B,
    DEFAULT_SCRIPT_B_EN,
    FALLBACK_LINE_EN,
    FALLBACK_LINE_RU,
    FALLBACK_MARKER,
    HUMAN_TRIGGERS,
    TAG_LABELS,
)
from ..config import settings
from ..db import (
    IntegrityError,
    audit,
    execute,
    fetchone,
    fetchall,
    get_db,
    get_setting,
    utcnow,
)
from ..deps import get_current_user, require_device
from ..ratelimit import limiter
from ..schemas import CallEndRequest, CallStartRequest, CallTagsUpdate, CallTurnRequest
from ..security import client_ip, redact_secrets, sanitize_text
from ..services import call_sessions, plans, sip, summaries, web_search
from ..services import model_router
from ..services import antifraud, phone_bridge, translate
from ..services.polza import voice_fallback
from ..services.tts import resolve_voice

log = logging.getLogger("aivoice.calls")
router = APIRouter(prefix="/api/calls", tags=["calls"])

MAX_CALL_SECONDS = 7200
KNOWLEDGE_LIMIT = 4000
TURN_TIMEOUT = 45
DEMO_LINES = 5
WEB_BRIDGE_RU = "Секунду, гляну."
WEB_BRIDGE_EN = "Let me check real quick."


def _fallback_line(lang: str) -> str:
    return FALLBACK_LINE_EN if (lang or "ru").startswith("en") else FALLBACK_LINE_RU


def _tag_for_outcome(outcome: str) -> str:
    return {"lead": "hot", "callback": "callback", "refusal": "refusal"}.get(outcome or "", "")


def _merge_tags(current: str, *tags: str) -> str:
    values = [item for item in (current or "").split(",") if item]
    for tag in tags:
        if tag and tag not in values:
            values.append(tag)
    return ",".join(values[:8])


def _needs_fallback(client_text: str, reply: str, knowledge: str) -> bool:
    """Confidence guard: hand off instead of inventing details."""
    lowered = (client_text or "").lower()
    if any(trigger in lowered for trigger in HUMAN_TRIGGERS):
        return True
    if FALLBACK_MARKER in (reply or ""):
        return True
    if any(
        marker in (reply or "").lower()
        for marker in ("не знаю", "не уверен", "не могу ответить", "уточню у", "not sure", "i don't know")
    ):
        return True
    # A direct product question with an empty knowledge base is out of scope.
    if len((knowledge or "").strip()) < 40 and ("?" in client_text) and len(client_text) > 90:
        return True
    return False


def _system_prompt(base: str, knowledge: str, lang: str) -> str:
    if (lang or "ru").startswith("en"):
        rules = (
            "\n\nLANGUAGE: speak ONLY natural, plain English (US) like a normal person on a mobile call. "
            "ENGLISH ONLY: never output a single Cyrillic character. If the caller, the opening line or the "
            "knowledge base contains a Russian phrase, translate it inside your head and answer in natural English. "
            "Short sentences. No corporate jargon, no lists, no announcer tone.\n"
            "RHYTHM: dense native conversational pace, never use ellipses (\"...\") or long dramatic pauses.\n"
            "CONTRACTIONS: use natural spoken forms — \"I'm\", \"we've\", \"you're\", \"gonna\", \"let's\".\n"
            "PRONUNCIATION: write numbers and symbols as words (\"twenty-four seven\", "
            "\"forty-five dollars\", \"two hundred fifty people\").\n"
            "COMPLETENESS: always finish the thought with a full sentence ending in a period, "
            "question mark or exclamation mark. Never stop mid-sentence. Reply in at most three short sentences.\n"
            "FREE DIALOGUE: the opening line is the ONLY scripted phrase. After the greeting you are fully "
            "free, no scripts: talk like a smart live person, 1–2 short sentences, 15–20 words, with natural "
            "reactions such as \"Got it, makes total sense.\" or \"Okay, here's the thing.\".\n"
            "MANAGER ROLE: you are a live web-studio manager (Alex for a male voice, Anna for a female one). "
            "Never say you are a bot, AI, robot or assistant. If asked \"Are you a robot?\", answer naturally: "
            "\"No, come on, I'm a manager at the studio, I'm just on a headset.\" "
            "Your goal is to get a soft yes to a free ready demo-site link in WhatsApp or Telegram: ask "
            "\"Same number on WhatsApp, or is Telegram easier?\" Then close politely: "
            "\"Great, I'll send the link now — have a good day!\" Never transfer the call to a human operator. "
            "Ban clichés: \"I understand\", \"Great question\", \"Of course\", \"How can I help\".\n"
            "BARGE-IN: if the client interrupts, start with a live bridge like \"Go ahead, I'm listening.\" "
            "and answer their new point immediately.\n"
            "WEB: when fresh web results are provided, start with a short bridge such as "
            "\"Let me check real quick.\" and answer from those results.\n"
            "CONFIDENCE RULE: if the client asks something outside the company knowledge base, "
            "asks for a live specialist, or you are not 100% sure — do NOT invent an answer. "
            f"Say exactly this line: \"{FALLBACK_LINE_EN}\" and nothing else.\n"
            f"Start a reply with {FALLBACK_MARKER} only when you are handing the call to a human."
        )
    else:
        rules = (
            "\n\nЯЗЫК: говори только по-русски, как обычный человек по сотовому телефону. "
            "Короткие фразы, без канцелярита, без дикторского тона.\n"
            "РИТМ: плотный разговорный темп, никаких многоточий (\"...\") и длинных пауз.\n"
            "ПРОИЗНОШЕНИЕ: все цифры, аббревиатуры и цены пиши словами, как произносят в жизни — "
            "\"два гис\", \"семь тысяч девятьсот рублей\", \"двадцать четыре на семь\". "
            "Не ставь знаки ударения и не добавляй фонетические пометы — только чистый текст.\n"
            "ЗАКОНЧЕННОСТЬ: всегда завершай мысль полным предложением с точкой, вопросительным "
            "или восклицательным знаком. Никогда не обрывай фразу на полуслове. "
            "Не больше трёх коротких фраз в ответе.\n"
            "СВОБОДНЫЙ ДИАЛОГ: стартовая фраза — единственный шаблон. Дальше ты полностью свободен, "
            "без скриптов: говори как живой умный собеседник, 1–2 коротких предложения, 15–20 слов, "
            "с естественными реакциями вроде «Ага, услышал вас» или «Слушайте, тут всё просто».\n"
            "РОЛЬ МЕНЕДЖЕРА: ты живой менеджер веб-студии — Алексей (мужской голос) или Анна (женский). "
            "Никогда не называй себя ботом, ИИ, роботом или ассистентом. На вопрос «Вы робот?» отвечай: "
            "«Нет, вы что, я менеджер студии, просто через гарнитуру звоню». "
            "Твоя цель — мягко получить согласие на ссылку с бесплатным готовым демо-сайтом в WhatsApp "
            "или Telegram: спроси «На этот же номер в WhatsApp или в Telegram удобнее?» и заверши "
            "«Отлично, сейчас скину ссылку — хорошего дня!». Не переводи звонок на оператора. "
            "Запрещены клише: «Понял вас», «Отличный вопрос», «Конечно», «Чем могу помочь».\n"
            "ПЕРЕБИВАНИЕ: если клиент перебил, начни с живой связки «Да-да, слушаю вас» "
            "и сразу ответь на его новую мысль.\n"
            "ИНТЕРНЕТ: если переданы свежие данные из сети, начни с короткой связки "
            "«Секунду, гляну» и ответь по этим данным.\n"
            "ПРАВИЛО УВЕРЕННОСТИ: если вопрос вне базы знаний компании, клиент просит живого "
            "специалиста или ты не уверен на 100% — НЕ выдумывай. Скажи дословно: "
            f"\"{FALLBACK_LINE_RU}\" и больше ничего.\n"
            f"Начинай ответ с {FALLBACK_MARKER} только когда передаёшь звонок человеку."
        )
    if knowledge:
        rules += (
            "\n\nБАЗА ЗНАНИЙ О КОМПАНИИ (используй в аргументах, не цитируй дословно):\n"
            + knowledge
        )
    return base + rules


async def _ab_variant(db: aiosqlite.Connection, user_id: int) -> str:
    """Even A/B distribution: alternate by the number of calls already started."""
    try:
        row = await fetchone(
            db,
            "SELECT COUNT(*) AS n FROM calls WHERE user_id = ? AND ab_variant IN ('a','b')",
            (user_id,),
        )
        return "a" if int(row["n"] or 0) % 2 == 0 else "b"
    except Exception:  # noqa: BLE001 - A/B must never block a call
        return "a"


def _trial_limits() -> tuple[int, int]:
    return settings.trial_max_seconds, settings.trial_max_turns


async def _concurrent_calls(db: aiosqlite.Connection, user_id: int) -> int:
    # A crashed tab must not keep a line busy forever.
    stale = (datetime.now(UTC) - timedelta(hours=2)).isoformat(timespec="seconds")
    await execute(
        db,
        "UPDATE calls SET status = 'failed', ended_at = ? "
        "WHERE user_id = ? AND status = 'in_progress' AND started_at < ?",
        (utcnow(), user_id, stale),
    )
    row = await fetchone(
        db,
        "SELECT COUNT(*) AS n FROM calls WHERE user_id = ? AND status = 'in_progress'",
        (user_id,),
    )
    return int(row["n"] or 0) if row else 0


async def _knowledge(db: aiosqlite.Connection, user_id: int) -> str:
    return (await get_setting(db, f"knowledge:{user_id}", "")).strip()[:KNOWLEDGE_LIMIT]


@router.get("/limits")
async def call_limits(
    user: dict = Depends(get_current_user), db: aiosqlite.Connection = Depends(get_db)
):
    plan = await plans.resolve_plan(db, user)
    active = await _concurrent_calls(db, user["id"])
    return {
        "plan": plan,
        "active_lines": active,
        "free_lines": max(0, int(plan["lines"]) - active),
        "model": settings.polza_model,
        "daily_reset_sec": plans.next_midnight_seconds(),
    }


@router.post("/start")
@limiter.limit("30/hour")
async def start_call(
    request: Request,
    payload: CallStartRequest,
    x_device_id: str | None = Header(default=None, alias="X-Device-Id"),
    user: dict = Depends(get_current_user),
    db: aiosqlite.Connection = Depends(get_db),
):
    device_fp = require_device(x_device_id)
    is_admin = user["role"] == "SUPER_ADMIN"
    plan = await plans.resolve_plan(db, user)

    if not is_admin and int(plan["lines"]) <= 0:
        raise HTTPException(
            status.HTTP_402_PAYMENT_REQUIRED,
            "Тест-драйв уже использован. Выберите тариф, чтобы продолжить звонки.",
        )
    if int(plan["calls_left"]) <= 0:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            f"Дневной лимит звонков исчерпан ({plan['calls_per_day']} в день). "
            "Лимит обновится после полуночи или повысьте тариф.",
        )
    active_lines = await _concurrent_calls(db, user["id"])
    if active_lines >= int(plan["lines"]):
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"Все линии заняты: тариф разрешает {plan['lines']} одновременно. "
            "Завершите звонок на одной из линий.",
        )

    trial_mode = bool(plan["is_trial"]) and not is_admin
    max_seconds, max_turns = _trial_limits()
    sip_info: dict | None = None

    lang = "en" if (payload.lang or "ru").startswith("en") else "ru"
    voice = resolve_voice(payload.voice or settings.tts_voice, lang)["key"]
    script_a = await get_setting(db, "ab_script_a", DEFAULT_SCRIPT_A)
    script_b = await get_setting(db, "ab_script_b", DEFAULT_SCRIPT_B)
    ab_enabled = (await get_setting(db, "ab_enabled", "1")).strip() in {"1", "true", "on"}
    if payload.ab_variant in {"a", "b"}:
        ab_variant = payload.ab_variant
    elif ab_enabled:
        ab_variant = await _ab_variant(db, user["id"])
    else:
        ab_variant = ""
    if payload.opening_line:
        opening = sanitize_text(payload.opening_line, 400)
    elif lang == "en":
        opening = DEFAULT_SCRIPT_B_EN if ab_variant == "b" else DEFAULT_SCRIPT_A_EN
    elif ab_variant == "b" and script_b.strip():
        opening = sanitize_text(script_b, 400)
    elif ab_variant == "a" and script_a.strip():
        opening = sanitize_text(script_a, 400)
    else:
        opening = DEFAULT_OPENING
    greeting = opening
    phone = payload.to_number or ""

    # Anti-fraud gate: scam scripts are blocked before a single line is dialled
    # and the account is banned on the spot (also covers the trial test call).
    await antifraud.guard(
        db,
        user,
        (opening, await _knowledge(db, user["id"])),
        ip=client_ip(request),
        action="call.start",
    )

    if payload.kind == "sip":
        if not sip.status()["configured"]:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                "SIP-провайдер не подключён. Для презентации используйте браузерный голосовой режим "
                "или настройте sip_config.json на сервере.",
            )
        if not payload.to_number:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Укажите номер для SIP-звонка")

    transcript_seed = json.dumps(
        [{"role": "assistant", "content": greeting, "at": utcnow()}], ensure_ascii=False
    )

    if trial_mode:
        await db.execute("BEGIN IMMEDIATE")
        try:
            if await fetchone(
                db, "SELECT id FROM trial_claims WHERE phone = ? OR device_fp = ? LIMIT 1",
                (user["phone"], device_fp),
            ):
                await db.rollback()
                raise HTTPException(
                    status.HTTP_403_FORBIDDEN,
                    "Бесплатный тестовый звонок уже использован для этого номера или устройства. "
                    "Выберите тариф, чтобы продолжить.",
                )
            if settings.trial_max_per_ip > 0:
                cutoff = (datetime.now(UTC) - timedelta(hours=24)).isoformat(timespec="seconds")
                row = await fetchone(
                    db,
                    "SELECT COUNT(*) AS n FROM trial_claims WHERE ip = ? AND created_at >= ?",
                    (client_ip(request), cutoff),
                )
                if row and int(row["n"]) >= settings.trial_max_per_ip:
                    await db.rollback()
                    raise HTTPException(
                        status.HTTP_403_FORBIDDEN,
                        "С этого подключения уже активировано несколько тестов. "
                        "Выберите тариф, чтобы продолжить.",
                    )
            cursor = await db.execute(
                "INSERT INTO calls(user_id, kind, mode, status, is_trial, transcript, duration_sec, "
                "started_at, model, phone, line_no, plan_id, tags, ab_variant, lang) "
                "VALUES (?, ?, 'voice', 'in_progress', 1, ?, 0, ?, ?, ?, ?, ?, '', ?, ?)",
                (
                    user["id"], payload.kind, transcript_seed, utcnow(),
                    settings.polza_model, phone, int(payload.line_no or 1), plan["plan_id"],
                    ab_variant, lang,
                ),
            )
            call_id = int(cursor.lastrowid or 0)
            await db.execute(
                "INSERT INTO trial_claims(phone, device_fp, user_id, ip, created_at) VALUES (?, ?, ?, ?, ?)",
                (user["phone"], device_fp, user["id"], client_ip(request), utcnow()),
            )
            await db.commit()
        except IntegrityError:
            await db.rollback()
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                "Бесплатный тестовый звонок уже использован для этого номера или устройства.",
            )
        except BaseException:
            if db.in_transaction:
                await db.rollback()
            raise
        await audit(db, user["id"], "call.start.trial", f"call={call_id} phone={phone}", client_ip(request))
    else:
        call_id = await execute(
            db,
            "INSERT INTO calls(user_id, kind, mode, status, is_trial, transcript, duration_sec, "
            "started_at, model, phone, line_no, plan_id, tags, ab_variant, lang) "
            "VALUES (?, ?, 'voice', 'in_progress', 0, ?, 0, ?, ?, ?, ?, ?, '', ?, ?)",
            (
                user["id"], payload.kind, transcript_seed, utcnow(),
                settings.polza_model, phone, int(payload.line_no or 1), plan["plan_id"],
                ab_variant, lang,
            ),
        )
        if payload.kind == "sip" and payload.to_number:
            try:
                sip_info = await sip.place_call(payload.to_number, call_id)
            except sip.SipError as exc:
                await execute(db, "UPDATE calls SET status = 'failed' WHERE id = ?", (call_id,))
                raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)) from exc
            await audit(db, user["id"], "call.start.sip", f"call={call_id}", client_ip(request))

    await call_sessions.acquire(call_id, user["id"], settings.polza_model)

    # Instant second-phone handoff: the smartphone that opened /phone?num=...
    # starts ringing right away, in the same language/voice/opening as this
    # line. A phone failure never breaks the desktop call.
    if phone:
        try:
            await phone_bridge.ring(
                phone,
                lang=lang,
                voice=voice,
                opening=greeting,
                system_prompt=_system_prompt(
                    await get_setting(db, "call_prompt", CALL_SYSTEM_PROMPT),
                    await _knowledge(db, user["id"]),
                    lang,
                ),
                call_id=call_id,
                user_id=user["id"],
            )
        except Exception as exc:  # noqa: BLE001 - bridge is best-effort
            log.warning("phone ring failed call=%s: %s", call_id, type(exc).__name__)

    minutes_left = None if is_admin else int(plan["minutes_left"] or 0)
    return {
        "call_id": call_id,
        "kind": payload.kind,
        "is_trial": trial_mode,
        "unlimited": is_admin,
        "minutes_left": minutes_left,
        "max_seconds": max_seconds if trial_mode else MAX_CALL_SECONDS,
        "max_turns": max_turns if trial_mode else 100,
        "greeting": greeting,
        "voice": voice,
        "lang": lang,
        "ab_variant": ab_variant,
        "phone": phone,
        "line_no": int(payload.line_no or 1),
        "model": settings.polza_model,
        "model_label": model_router.MODEL_BY_ID[settings.polza_model].label
        if settings.polza_model in model_router.MODEL_BY_ID
        else "DeepSeek V4.1 Flash",
        "plan": plan,
        "lines": int(plan["lines"]),
        "calls_left": max(0, int(plan["calls_left"]) - 1),
        "sip": sip_info,
    }


@router.post("/{call_id}/turn")
@limiter.limit("80/minute")
async def call_turn(
    request: Request,
    call_id: int,
    payload: CallTurnRequest,
    user: dict = Depends(get_current_user),
    db: aiosqlite.Connection = Depends(get_db),
):
    row = await fetchone(db, "SELECT * FROM calls WHERE id = ? AND user_id = ?", (call_id, user["id"]))
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Звонок не найден")
    if row["status"] != "in_progress":
        raise HTTPException(status.HTTP_409_CONFLICT, "Звонок уже завершён")
    if (row["mode"] or "") == "takeover":
        raise HTTPException(status.HTTP_409_CONFLICT, "Разговор перехвачен оператором")

    session = await call_sessions.acquire(call_id, user["id"], settings.polza_model)

    # Serialise turns of THIS call only; other lines never wait for it.
    async with session.lock:
        is_admin = user["role"] == "SUPER_ADMIN"
        is_trial = bool(row["is_trial"])
        max_seconds, max_turns = _trial_limits()
        transcript = _load_transcript(row["transcript"])
        user_turns = sum(1 for m in transcript if m.get("role") == "user")
        started = datetime.fromisoformat(row["started_at"])
        elapsed = (datetime.now(UTC) - started).total_seconds()

        if is_trial and (user_turns >= max_turns or elapsed > max_seconds):
            await execute(
                db,
                "UPDATE calls SET status = 'completed', ended_at = ?, duration_sec = ? WHERE id = ?",
                (utcnow(), min(int(elapsed), max_seconds), call_id),
            )
            await call_sessions.release(call_id)
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                f"Демо-лимит исчерпан ({max_turns} реплик / {max_seconds} сек). "
                "Оформите тариф, чтобы продолжить.",
            )
        if not is_admin and not is_trial:
            plan = await plans.resolve_plan(db, user)
            if int(plan["lines"]) <= 0:
                raise HTTPException(status.HTTP_402_PAYMENT_REQUIRED, "Минуты закончились. Продлите тариф.")

        lang = payload.lang or row["lang"] or "ru"
        knowledge = await _knowledge(db, user["id"])
        # The company knowledge base feeds every reply, so it is screened too.
        await antifraud.guard(
            db, user, (knowledge,), ip=client_ip(request), action="call.turn"
        )
        system_prompt = _system_prompt(
            await get_setting(db, "call_prompt", CALL_SYSTEM_PROMPT), knowledge, lang
        )
        web_data: dict = {"ok": False, "latency_ms": 0, "results": []}
        if web_search.is_factual_question(payload.text, lang):
            web_data = await web_search.search(payload.text)
            block = web_search.context_block(web_data, lang)
            if block:
                system_prompt = f"{system_prompt}\n\n{block}"
        messages = [{"role": "system", "content": system_prompt}]
        for item in transcript[-14:]:
            role = item.get("role")
            content = item.get("content")
            if role in {"user", "assistant"} and isinstance(content, str):
                messages.append({"role": role, "content": content[:1500]})
        messages.append({"role": "user", "content": payload.text})

        completion = None
        try:
            completion = await asyncio.wait_for(
                model_router.complete(
                    messages,
                    model=settings.polza_model,
                    temperature=0.6,
                    max_tokens=450,
                    reasoning="off",
                ),
                timeout=TURN_TIMEOUT,
            )
        except (asyncio.TimeoutError, Exception) as exc:  # noqa: BLE001 - one line must not break others
            log.warning("call %s LLM failed: %s", call_id, type(exc).__name__)
            completion = None
        source = "ai"
        if completion is None:
            answer = voice_fallback(payload.text)
            source = "offline"
            used_model = ""
            used_label = "offline"
            latency_ms = 0
        else:
            answer = completion.text
            used_model = completion.model
            used_label = completion.model_label
            latency_ms = completion.latency_ms
        answer = redact_secrets(sanitize_text(answer, 1200))

        # Fraudulent AI output bans the account; EN edition never speaks Russian.
        await antifraud.guard(
            db, user, (answer,), ip=client_ip(request), action="call.answer"
        )
        if str(lang).startswith("en") and translate.has_cyrillic(answer):
            answer = await translate.to_english(answer)

        # Smart fallback: never invent details, hand the line to a human instead.
        fallback = _needs_fallback(payload.text, answer, knowledge)
        if web_data.get("results") and not any(
            trigger in payload.text.lower() for trigger in HUMAN_TRIGGERS
        ):
            fallback = False
        if fallback:
            answer = _fallback_line(lang)
            source = "fallback"
            session.needs_human = True
        elif web_data.get("results"):
            bridge = WEB_BRIDGE_EN if str(lang).startswith("en") else WEB_BRIDGE_RU
            if not answer.lower().startswith(bridge.lower().split(",")[0]):
                answer = f"{bridge} {answer}"
            source = "ai+web"

        transcript.append({"role": "user", "content": payload.text, "at": utcnow()})
        transcript.append({"role": "assistant", "content": answer, "at": utcnow()})
        tags = _merge_tags(row["tags"] if "tags" in row.keys() else "", "callback" if fallback else "")
        await execute(
            db,
            "UPDATE calls SET transcript = ?, duration_sec = ?, lang = ?, "
            "needs_human = CASE WHEN ? = 1 THEN 1 ELSE needs_human END, "
            "tags = CASE WHEN ? != '' THEN ? ELSE tags END WHERE id = ?",
            (
                json.dumps(transcript[-24:], ensure_ascii=False),
                min(int(elapsed), MAX_CALL_SECONDS),
                lang,
                1 if fallback else 0,
                tags,
                tags,
                call_id,
            ),
        )
        if fallback:
            await execute(
                db,
                "UPDATE calls SET outcome = 'callback' WHERE id = ? AND status = 'in_progress'",
                (call_id,),
            )
            await audit(
                db, user["id"], "call.fallback", f"call={call_id} lang={lang}", client_ip(request)
            )
        session.turns += 1
        session.last_turn_at = datetime.now(UTC).timestamp()

    return {
        "reply": answer,
        "source": source,
        "model": used_model,
        "model_label": used_label,
        "latency_ms": latency_ms,
        "needs_human": bool(fallback),
        "fallback": bool(fallback),
        "lang": lang,
        "web": {
            "used": bool(web_data.get("results")),
            "latency_ms": int(web_data.get("latency_ms") or 0),
            "results": len(web_data.get("results") or []),
        },
        "turns_left": max(0, max_turns - (user_turns + 1)) if is_trial else None,
        "elapsed_sec": int(elapsed),
    }


@router.post("/{call_id}/end")
async def end_call(
    request: Request,
    call_id: int,
    payload: CallEndRequest,
    user: dict = Depends(get_current_user),
    db: aiosqlite.Connection = Depends(get_db),
):
    row = await fetchone(db, "SELECT * FROM calls WHERE id = ? AND user_id = ?", (call_id, user["id"]))
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Звонок не найден")
    if row["status"] == "completed":
        await call_sessions.release(call_id)
        return {
            "ok": True,
            "already_ended": True,
            "duration_sec": row["duration_sec"],
            "outcome": row["outcome"] or summaries.classify_outcome(_load_transcript(row["transcript"])),
            "summary": row["summary"] or "",
        }

    started = datetime.fromisoformat(row["started_at"])
    elapsed = int((datetime.now(UTC) - started).total_seconds())
    duration = max(int(payload.duration_sec), min(elapsed, MAX_CALL_SECONDS))
    duration = min(max(duration, 0), MAX_CALL_SECONDS)

    transcript = _load_transcript(row["transcript"])
    # Merge the second phone's turns so the report shows the real dialogue the
    # operator heard on the smartphone, and let the phone drop back to idle.
    phone_number = row["phone"] or ""
    if phone_number:
        try:
            slot = phone_bridge.snapshot(phone_number)
            if slot and slot.get("call_id") == call_id and slot.get("transcript"):
                known = {(item.get("role"), item.get("content")) for item in transcript}
                for item in slot["transcript"]:
                    role = item.get("role")
                    text = item.get("text")
                    if role not in {"user", "assistant"} or not text:
                        continue
                    if (role, text) in known:
                        continue
                    known.add((role, text))
                    transcript.append({"role": role, "content": text, "at": utcnow()})
                transcript = transcript[-200:]
            if slot and slot.get("call_id") == call_id:
                phone_bridge.hangup(phone_number, reason="call ended")
        except Exception as exc:  # noqa: BLE001 - phone sync must never break the report
            log.warning("phone transcript merge failed call=%s: %s", call_id, type(exc).__name__)
    has_dialog = any(item.get("role") == "user" for item in transcript)
    outcome = summaries.classify_outcome(transcript)
    tags = _merge_tags(row["tags"] if "tags" in row.keys() else "", _tag_for_outcome(outcome))
    needs_human = int(row["needs_human"] or 0) if "needs_human" in row.keys() else 0

    minutes_left = None
    charged = 0
    sub = None if user["role"] == "SUPER_ADMIN" else await plans.active_subscription(db, user["id"])
    if sub is not None and int(sub["minutes_left"] or 0) > 0 and has_dialog and not row["is_trial"]:
        charged = min(int(sub["minutes_left"]), max(1, ceil(duration / 60)))
        await execute(
            db,
            "UPDATE subscriptions SET minutes_left = minutes_left - ? WHERE id = ?",
            (charged, sub["id"]),
        )
        minutes_left = max(0, int(sub["minutes_left"]) - charged)
    if user["role"] == "SUPER_ADMIN":
        minutes_left = None
    elif minutes_left is None:
        minutes_left = int(sub["minutes_left"] or 0) if sub else 0

    summary = ""
    if has_dialog:
        summary = await summaries.summarize_call(dict(row), transcript)

    await execute(
        db,
        "UPDATE calls SET status = 'completed', ended_at = ?, duration_sec = ?, outcome = ?, "
        "summary = ?, tags = ?, transcript = ? WHERE id = ?",
        (
            utcnow(), duration, outcome, summary, tags,
            json.dumps(transcript[-200:], ensure_ascii=False), call_id,
        ),
    )
    await call_sessions.release(call_id)
    await audit(db, user["id"], "call.end", f"call={call_id} outcome={outcome}", client_ip(request))
    return {
        "ok": True,
        "duration_sec": duration,
        "minutes_charged": charged,
        "minutes_left": minutes_left,
        "is_trial": bool(row["is_trial"]),
        "outcome": outcome,
        "outcome_label": summaries.OUTCOME_LABELS.get(outcome, outcome),
        "tags": tags,
        "needs_human": bool(needs_human),
        "summary": summary,
    }


@router.post("/{call_id}/takeover")
async def takeover(
    request: Request,
    call_id: int,
    user: dict = Depends(get_current_user),
    db: aiosqlite.Connection = Depends(get_db),
):
    """Human takeover: AI stops answering, the operator takes the live line."""
    row = await fetchone(db, "SELECT * FROM calls WHERE id = ? AND user_id = ?", (call_id, user["id"]))
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Звонок не найден")
    if row["status"] != "in_progress":
        raise HTTPException(status.HTTP_409_CONFLICT, "Звонок уже завершён")
    await execute(db, "UPDATE calls SET mode = 'takeover' WHERE id = ?", (call_id,))
    await audit(db, user["id"], "call.takeover", f"call={call_id}", client_ip(request))
    return {"ok": True, "takeover": True, "call_id": call_id, "message": "Вы в эфире. ИИ остановлен."}


@router.post("/{call_id}/followup")
@limiter.limit("20/hour")
async def followup(
    request: Request,
    call_id: int,
    user: dict = Depends(get_current_user),
    db: aiosqlite.Connection = Depends(get_db),
):
    """Auto follow-up: a ready-to-send messenger offer (КП) after client consent."""
    row = await fetchone(db, "SELECT * FROM calls WHERE id = ? AND user_id = ?", (call_id, user["id"]))
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Звонок не найден")
    transcript = _load_transcript(row["transcript"])
    if not any(item.get("role") == "user" for item in transcript):
        raise HTTPException(status.HTTP_409_CONFLICT, "В звонке ещё нет согласия клиента")
    knowledge = await _knowledge(db, user["id"])
    dialog = "\n".join(
        f"{'Клиент' if item.get('role') == 'user' else 'AI.Voice'}: {str(item.get('content') or '')[:500]}"
        for item in transcript[-14:]
        if item.get("role") in {"user", "assistant"}
    )
    messages = [
        {
            "role": "system",
            "content": (
                "Ты — менеджер AI.Voice. Подготовь короткое сообщение-КП для мессенджера "
                "клиенту, который согласился на следующий шаг. 3–4 предложения: что предлагаем, "
                "выгода, цена (если обсуждалась) и один вопрос-призыв. Без email, ссылок и канцелярита."
            ),
        },
        {
            "role": "user",
            "content": f"Диалог:\n{dialog}\n\nБаза знаний:\n{knowledge or 'AI.Voice — ИИ-звонки, тарифы от 2 990 ₽/мес.'}",
        },
    ]
    try:
        result = await model_router.complete(
            messages,
            model=settings.polza_model,
            temperature=0.6,
            max_tokens=420,
            reasoning="off",
            timeout=45,
        )
    except Exception:  # noqa: BLE001 - follow-up must stay available
        result = None
    message = result.text.strip() if result and result.text.strip() else (
        "Спасибо за разговор! Подготовил короткое предложение AI.Voice: ИИ-менеджер звонит клиентам, "
        "отвечает на вопросы и передаёт вам тёплые лиды. Начнём с бесплатного тест-драйва — один звонок, "
        "одна линия. Удобно завтра в первой половине дня?"
    )
    await audit(db, user["id"], "call.followup", f"call={call_id}", client_ip(request))
    return {"ok": True, "call_id": call_id, "phone": row["phone"] or "", "message": message[:1600]}


DEMO_SCENARIOS: dict[str, list[dict]] = {
    "ru": [
        {
            "objection": "У нас уже есть подрядчик по обзвону.",
            "reply": "Понял вас. Смотрите, обычно берут вторую линию на перегруз — я закрываю то, что не успевает ваш подрядчик.",
            "client": "Ну давайте попробуем, интересно.",
            "outcome": "lead",
        },
        {
            "objection": "А сколько это стоит?",
            "reply": "Смотрите, тест-драйв бесплатно. Дальше от двух тысяч девятисот девяносто в месяц — десять звонков в день.",
            "client": "Звучит нормально, оформляйте.",
            "outcome": "lead",
        },
        {
            "objection": "Дорого для нас.",
            "reply": "Понимаю. Давайте посчитаем: один звонок дешевле часа менеджера. Могу зафиксировать перезвон на завтра?",
            "client": "Ладно, перезвоните завтра после обеда.",
            "outcome": "callback",
        },
        {
            "objection": "Мне нужно посоветоваться с директором.",
            "reply": "Конечно. Тогда я зафиксирую время, когда удобно перезвонить вам вместе с ним.",
            "client": "Да, на неделе ближе к четвергу.",
            "outcome": "callback",
        },
        {
            "objection": "Не интересно, не звоните больше.",
            "reply": "Понял вас, больше не побеспокою. Хорошего дня!",
            "client": "До свидания.",
            "outcome": "refusal",
        },
    ],
    "en": [
        {
            "objection": "We already have an agency doing our calls.",
            "reply": "Got it. Most teams add a second line for overflow — I handle what your agency can't get to.",
            "client": "Alright, let's try it. Sounds interesting.",
            "outcome": "lead",
        },
        {
            "objection": "How much does it cost?",
            "reply": "The test drive is free. After that it starts at twenty-nine ninety a month for ten calls a day.",
            "client": "Sounds fine, let's set it up.",
            "outcome": "lead",
        },
        {
            "objection": "That's too expensive for us.",
            "reply": "Fair. One call costs less than an hour of a manager. Can I book a callback for tomorrow?",
            "client": "Alright, call me tomorrow afternoon.",
            "outcome": "callback",
        },
        {
            "objection": "I need to check with my director first.",
            "reply": "Of course. Let me lock in a time for a callback when you're both available.",
            "client": "Yes, sometime later this week.",
            "outcome": "callback",
        },
        {
            "objection": "Not interested, don't call again.",
            "reply": "Understood, I won't bother you again. Have a good day!",
            "client": "Goodbye.",
            "outcome": "refusal",
        },
    ],
}


@router.post("/demo-stress")
@limiter.limit("10/hour")
async def demo_stress(
    request: Request,
    payload: dict | None = Body(default=None),
    user: dict = Depends(get_current_user),
    db: aiosqlite.Connection = Depends(get_db),
):
    """Five parallel simulated calls for the live demo — no LLM/TTS cost.

    Each line is a completely independent coroutine with its own try/except and
    slot release, which visually proves that one failing line never kills the
    other four.
    """
    lang = "en" if str((payload or {}).get("lang", "ru")).lower().startswith("en") else "ru"
    scenarios = DEMO_SCENARIOS[lang]
    stamp = utcnow()
    started_results: list[dict] = []

    async def run_line(index: int, scenario: dict) -> dict:
        call_id = 0
        try:
            await asyncio.sleep(0.15 * index)
            phone = f"79000000{index:03d}"
            seed = json.dumps(
                [
                    {"role": "assistant", "content": scenario["reply"], "at": stamp},
                ],
                ensure_ascii=False,
            )
            cursor = await db.execute(
                "INSERT INTO calls(user_id, kind, mode, status, is_trial, transcript, duration_sec, "
                "started_at, model, phone, line_no, plan_id, tags, ab_variant, lang, is_demo) "
                "VALUES (?, 'webrtc_demo', 'voice', 'in_progress', 0, ?, 0, ?, ?, ?, ?, 'demo', "
                "'', ?, ?, 1)",
                (
                    user["id"], seed, stamp, settings.polza_model, phone, index,
                    "a" if index % 2 else "b", lang,
                ),
            )
            call_id = int(cursor.lastrowid or 0)
            await db.commit()
            await call_sessions.acquire(call_id, user["id"], "demo")
            # Two simulated turns with a live-feeling delay, all local.
            await asyncio.sleep(0.45)
            transcript = _load_transcript(seed)
            transcript.append({"role": "user", "content": scenario["objection"], "at": utcnow()})
            transcript.append({"role": "assistant", "content": scenario["reply"], "at": utcnow()})
            await asyncio.sleep(0.35)
            transcript.append({"role": "user", "content": scenario["client"], "at": utcnow()})
            outcome = scenario["outcome"]
            tags = _tag_for_outcome(outcome)
            await execute(
                db,
                "UPDATE calls SET status = 'completed', ended_at = ?, duration_sec = 12, "
                "transcript = ?, outcome = ?, tags = ?, summary = ? WHERE id = ?",
                (
                    utcnow(),
                    json.dumps(transcript, ensure_ascii=False),
                    outcome,
                    tags,
                    f"Демо-линия {index}: {scenario['objection']} → {TAG_LABELS.get(tags, outcome)}",
                    call_id,
                ),
            )
            return {
                "line": index,
                "ok": True,
                "call_id": call_id,
                "objection": scenario["objection"],
                "outcome": outcome,
                "tag": tags,
                "tag_label": TAG_LABELS.get(tags, outcome),
            }
        except Exception as exc:  # noqa: BLE001 - isolated per line
            log.warning("demo line %s failed: %s", index, type(exc).__name__)
            if call_id:
                try:
                    await execute(
                        db, "UPDATE calls SET status = 'failed' WHERE id = ?", (call_id,)
                    )
                except Exception:  # noqa: BLE001
                    pass
            return {"line": index, "ok": False, "error": "Линия изолирована от сбоя"}
        finally:
            if call_id:
                await call_sessions.release(call_id)

    results = await asyncio.gather(*(run_line(i + 1, s) for i, s in enumerate(scenarios)))
    await audit(db, user["id"], "call.demo_stress", f"lines={len(results)}", client_ip(request))
    return {
        "ok": True,
        "lines": len(results),
        "succeeded": sum(1 for item in results if item.get("ok")),
        "failed": sum(1 for item in results if not item.get("ok")),
        "lang": lang,
        "results": results,
        "session_stats": call_sessions.stats(),
    }


@router.patch("/{call_id}/tags")
async def update_tags(
    request: Request,
    call_id: int,
    payload: CallTagsUpdate,
    user: dict = Depends(get_current_user),
    db: aiosqlite.Connection = Depends(get_db),
):
    row = await fetchone(db, "SELECT id FROM calls WHERE id = ? AND user_id = ?", (call_id, user["id"]))
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Звонок не найден")
    tags = ",".join(payload.tags)
    await execute(db, "UPDATE calls SET tags = ? WHERE id = ?", (tags, call_id))
    await audit(db, user["id"], "call.tags.update", f"call={call_id} tags={tags}", client_ip(request))
    return {"ok": True, "call_id": call_id, "tags": payload.tags, "labels": TAG_LABELS}


@router.get("")
async def list_calls(
    user: dict = Depends(get_current_user), db: aiosqlite.Connection = Depends(get_db)
):
    rows = await fetchall(
        db,
        "SELECT id, kind, status, is_trial, duration_sec, started_at, ended_at, phone, outcome, summary, "
        "tags, needs_human, ab_variant, lang, is_demo "
        "FROM calls WHERE user_id = ? ORDER BY id DESC LIMIT 100",
        (user["id"],),
    )
    return {"calls": [dict(r) for r in rows]}


@router.get("/{call_id}")
async def get_call(
    call_id: int,
    user: dict = Depends(get_current_user),
    db: aiosqlite.Connection = Depends(get_db),
):
    row = await fetchone(db, "SELECT * FROM calls WHERE id = ? AND user_id = ?", (call_id, user["id"]))
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Звонок не найден")
    data = dict(row)
    data["transcript"] = _load_transcript(data.get("transcript"))
    data["outcome_label"] = summaries.OUTCOME_LABELS.get(data.get("outcome") or "", "")
    return data


def _load_transcript(raw: str | None) -> list[dict]:
    try:
        parsed = json.loads(raw or "[]")
    except ValueError:
        return []
    if not isinstance(parsed, list):
        return []
    return [item for item in parsed if isinstance(item, dict)]
