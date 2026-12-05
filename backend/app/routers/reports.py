"""Personal cabinet: call journal, metrics, AI summaries, CSV export and knowledge base."""
from __future__ import annotations

import csv
import io
import json
import logging
import os
from pathlib import Path

import aiosqlite
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import Response

from ..catalog import (
    DEFAULT_SCRIPT_A,
    DEFAULT_SCRIPT_B,
    FALLBACK_LINE_EN,
    FALLBACK_LINE_RU,
    TAG_LABELS,
)
from ..config import settings
from ..db import execute, fetchall, fetchone, get_db, get_setting, utcnow
from ..deps import get_current_user
from ..ratelimit import limiter
from ..schemas import ABUpdate, KnowledgeUpdate
from ..services import model_router, plans, summaries
from ..services import antifraud
from ..security import client_ip

log = logging.getLogger("aivoice.reports")
router = APIRouter(prefix="/api/reports", tags=["reports"])

KNOWLEDGE_LIMIT = 4000


def _load_transcript(raw: str | None) -> list[dict]:
    try:
        parsed = json.loads(raw or "[]")
    except ValueError:
        return []
    return [item for item in parsed if isinstance(item, dict)] if isinstance(parsed, list) else []


def _tags(row) -> list[str]:
    try:
        raw = row["tags"] if "tags" in row.keys() else ""
    except Exception:  # noqa: BLE001
        raw = ""
    return [item for item in str(raw or "").split(",") if item]


def _tag_labels(tags: list[str]) -> str:
    return ", ".join(TAG_LABELS.get(tag, tag) for tag in tags)


@router.get("/summary")
async def summary(
    user: dict = Depends(get_current_user), db: aiosqlite.Connection = Depends(get_db)
):
    plan = await plans.resolve_plan(db, user)
    row = await fetchone(
        db,
        "SELECT COUNT(*) AS total, COALESCE(AVG(duration_sec), 0) AS avg_duration, "
        "COALESCE(SUM(CASE WHEN outcome = 'lead' THEN 1 ELSE 0 END), 0) AS leads, "
        "COALESCE(SUM(CASE WHEN outcome = 'callback' THEN 1 ELSE 0 END), 0) AS callbacks, "
        "COALESCE(SUM(CASE WHEN outcome = 'refusal' THEN 1 ELSE 0 END), 0) AS refusals, "
        "COALESCE(SUM(CASE WHEN needs_human = 1 THEN 1 ELSE 0 END), 0) AS needs_human, "
        "COALESCE(SUM(CASE WHEN outcome = 'no_answer' OR outcome = '' THEN 1 ELSE 0 END), 0) AS missed "
        "FROM calls WHERE user_id = ? AND status = 'completed'",
        (user["id"],),
    )
    total = int(row["total"] or 0) if row else 0
    leads = int(row["leads"] or 0) if row else 0
    success = round((leads / total) * 100, 1) if total else 0.0
    return {
        "total_calls": total,
        "avg_duration_sec": int(round(float(row["avg_duration"] or 0))) if row else 0,
        "success_rate": success,
        "calls_left_today": int(plan["calls_left"]),
        "calls_today": int(plan["calls_today"]),
        "calls_per_day": int(plan["calls_per_day"]),
        "plan": plan,
        "outcomes": {
            "lead": leads,
            "callback": int(row["callbacks"] or 0) if row else 0,
            "refusal": int(row["refusals"] or 0) if row else 0,
            "no_answer": int(row["missed"] or 0) if row else 0,
            "needs_human": int(row["needs_human"] or 0) if row else 0,
        },
        "tags": TAG_LABELS,
        "labels": summaries.OUTCOME_LABELS,
    }


@router.get("/calls")
async def calls(
    outcome: str = Query(default="all", pattern=r"^(all|lead|callback|refusal|no_answer)$"),
    tag: str = Query(default="all", pattern=r"^(all|hot|callback|refusal)$"),
    user: dict = Depends(get_current_user),
    db: aiosqlite.Connection = Depends(get_db),
):
    clauses = ["user_id = ?"]
    params: list = [user["id"]]
    if outcome != "all":
        clauses.append("outcome = ?")
        params.append(outcome)
    if tag != "all":
        clauses.append("(',' || tags || ',') LIKE ?")
        params.append(f"%,{tag},%")
    rows = await fetchall(
        db,
        "SELECT id, phone, duration_sec, started_at, ended_at, status, outcome, summary, is_trial, "
        "tags, needs_human, ab_variant, lang, is_demo FROM calls WHERE "
        + " AND ".join(clauses)
        + " ORDER BY id DESC LIMIT 300",
        tuple(params),
    )
    return {
        "calls": [
            {
                **dict(r),
                "outcome_label": summaries.OUTCOME_LABELS.get(r["outcome"] or "", "—"),
                "tag_labels": _tag_labels(_tags(r)),
            }
            for r in rows
        ],
        "labels": summaries.OUTCOME_LABELS,
        "tags": TAG_LABELS,
    }


@router.get("/calls/{call_id}")
async def call_detail(
    call_id: int,
    user: dict = Depends(get_current_user),
    db: aiosqlite.Connection = Depends(get_db),
):
    row = await fetchone(db, "SELECT * FROM calls WHERE id = ? AND user_id = ?", (call_id, user["id"]))
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Звонок не найден")
    data = dict(row)
    transcript = _load_transcript(data.get("transcript"))
    data["transcript"] = transcript
    data["outcome_label"] = summaries.OUTCOME_LABELS.get(data.get("outcome") or "", "—")
    data["tags"] = [item for item in str(data.get("tags") or "").split(",") if item]
    data["tag_labels"] = _tag_labels(data["tags"])
    data["needs_human"] = bool(data.get("needs_human"))
    data["fallback_line"] = (
        FALLBACK_LINE_EN if str(data.get("lang") or "ru").startswith("en") else FALLBACK_LINE_RU
    )
    if not data.get("summary") and any(item.get("role") == "user" for item in transcript):
        generated = await summaries.summarize_call(data, transcript)
        if generated:
            await execute(db, "UPDATE calls SET summary = ? WHERE id = ?", (generated, call_id))
            data["summary"] = generated
    return data


@router.get("/export.csv")
async def export_csv(
    user: dict = Depends(get_current_user), db: aiosqlite.Connection = Depends(get_db)
):
    rows = await fetchall(
        db,
        "SELECT id, phone, started_at, duration_sec, status, outcome, summary, transcript, "
        "tags, ab_variant, lang, needs_human "
        "FROM calls WHERE user_id = ? ORDER BY id DESC LIMIT 5000",
        (user["id"],),
    )
    buffer = io.StringIO()
    buffer.write("\ufeff")
    writer = csv.writer(buffer, delimiter=";", lineterminator="\r\n")
    writer.writerow(
        ["ID", "Дата", "Номер", "Длительность, сек", "Статус", "Результат", "Теги",
         "A/B", "Язык", "Требует человека", "ИИ-резюме", "Расшифровка"]
    )
    for row in rows:
        transcript = _load_transcript(row["transcript"])
        dialog = " | ".join(
            f"{'Клиент' if item.get('role') == 'user' else 'AI.Voice'}: {item.get('content')}"
            for item in transcript
            if item.get("role") in {"user", "assistant"}
        )
        writer.writerow(
            [
                row["id"],
                row["started_at"],
                row["phone"] or "",
                row["duration_sec"],
                row["status"],
                summaries.OUTCOME_LABELS.get(row["outcome"] or "", "—"),
                _tag_labels(_tags(row)),
                row["ab_variant"] or "",
                row["lang"] or "ru",
                "да" if int(row["needs_human"] or 0) else "нет",
                row["summary"] or "",
                dialog[:3000],
            ]
        )
    stamp = utcnow()[:10]
    return Response(
        content=buffer.getvalue().encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="ai-voice-report-{stamp}.csv"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/trend")
async def trend(
    days: int = Query(default=14, ge=3, le=60),
    user: dict = Depends(get_current_user),
    db: aiosqlite.Connection = Depends(get_db),
):
    """Daily call dynamics + conversion into hot leads (for the SVG chart)."""
    from datetime import UTC, datetime, timedelta

    start = (datetime.now(UTC) - timedelta(days=days - 1)).date()
    rows = await fetchall(
        db,
        "SELECT substr(started_at, 1, 10) AS day, COUNT(*) AS total, "
        "COALESCE(SUM(CASE WHEN outcome = 'lead' THEN 1 ELSE 0 END), 0) AS leads, "
        "COALESCE(SUM(CASE WHEN (',' || tags || ',') LIKE '%,hot,%' THEN 1 ELSE 0 END), 0) AS hot "
        "FROM calls WHERE user_id = ? AND status = 'completed' AND started_at >= ? "
        "GROUP BY day ORDER BY day",
        (user["id"], start.isoformat()),
    )
    by_day = {r["day"]: r for r in rows}
    series = []
    for offset in range(days):
        day = (start + timedelta(days=offset)).isoformat()
        item = by_day.get(day)
        total = int(item["total"] or 0) if item else 0
        leads = int(item["leads"] or 0) if item else 0
        hot = int(item["hot"] or 0) if item else 0
        series.append(
            {
                "day": day,
                "total": total,
                "leads": leads,
                "hot": hot,
                "conversion": round((hot / total) * 100, 1) if total else 0.0,
            }
        )
    return {"days": days, "series": series, "tags": TAG_LABELS}


@router.get("/ab")
async def ab_status(
    user: dict = Depends(get_current_user), db: aiosqlite.Connection = Depends(get_db)
):
    rows = await fetchall(
        db,
        "SELECT COALESCE(NULLIF(ab_variant, ''), 'none') AS variant, COUNT(*) AS calls, "
        "COALESCE(SUM(CASE WHEN outcome = 'lead' THEN 1 ELSE 0 END), 0) AS leads, "
        "COALESCE(SUM(CASE WHEN (',' || tags || ',') LIKE '%,hot,%' THEN 1 ELSE 0 END), 0) AS hot "
        "FROM calls WHERE user_id = ? AND status = 'completed' GROUP BY variant",
        (user["id"],),
    )
    variants = {
        r["variant"]: {
            "calls": int(r["calls"] or 0),
            "leads": int(r["leads"] or 0),
            "hot": int(r["hot"] or 0),
            "conversion": round((int(r["leads"] or 0) / int(r["calls"]) * 100), 1) if r["calls"] else 0.0,
        }
        for r in rows
    }
    for key in ("a", "b"):
        variants.setdefault(key, {"calls": 0, "leads": 0, "hot": 0, "conversion": 0.0})
    winner = ""
    a, b = variants["a"], variants["b"]
    if a["hot"] != b["hot"]:
        winner = "a" if a["hot"] > b["hot"] else "b"
    elif a["leads"] != b["leads"]:
        winner = "a" if a["leads"] > b["leads"] else "b"
    return {
        "enabled": (await get_setting(db, "ab_enabled", "1")).strip() in {"1", "true", "on"},
        "script_a": await get_setting(db, "ab_script_a", DEFAULT_SCRIPT_A),
        "script_b": await get_setting(db, "ab_script_b", DEFAULT_SCRIPT_B),
        "variants": variants,
        "winner": winner,
    }


@router.put("/ab")
@limiter.limit("20/minute")
async def save_ab(
    request: Request,
    payload: ABUpdate,
    user: dict = Depends(get_current_user),
    db: aiosqlite.Connection = Depends(get_db),
):
    values = {
        "ab_enabled": "1" if payload.enabled else "0",
        "ab_script_a": payload.script_a or DEFAULT_SCRIPT_A,
        "ab_script_b": payload.script_b or DEFAULT_SCRIPT_B,
    }
    await antifraud.guard(
        db,
        user,
        (values["ab_script_a"], values["ab_script_b"]),
        ip=client_ip(request),
        action="reports.ab_script",
    )
    for key, value in values.items():
        await execute(
            db,
            "INSERT INTO settings(key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )
    return {"ok": True, "enabled": payload.enabled, "script_a": values["ab_script_a"], "script_b": values["ab_script_b"]}


@router.get("/notifications")
async def notifications(
    user: dict = Depends(get_current_user), db: aiosqlite.Connection = Depends(get_db)
):
    """Calls handed to a human: fallback was triggered or the client asked for a person."""
    rows = await fetchall(
        db,
        "SELECT id, phone, started_at, outcome, summary, tags, needs_human, lang FROM calls "
        "WHERE user_id = ? AND needs_human = 1 ORDER BY id DESC LIMIT 50",
        (user["id"],),
    )
    return {
        "count": len(rows),
        "items": [
            {
                "id": r["id"],
                "phone": r["phone"] or "",
                "started_at": r["started_at"],
                "outcome": r["outcome"] or "",
                "outcome_label": summaries.OUTCOME_LABELS.get(r["outcome"] or "", "—"),
                "summary": r["summary"] or "",
                "tags": _tags(r),
                "lang": r["lang"] or "ru",
            }
            for r in rows
        ],
    }


def _pdf_font() -> tuple[str, str]:
    """Find a Unicode TTF so the Russian report is not transliterated."""
    candidates = [
        Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts" / "arial.ttf",
        Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts" / "segoeui.ttf",
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
        Path("/Library/Fonts/Arial.ttf"),
    ]
    for path in candidates:
        if path.is_file():
            return str(path), "voicefont"
    return "", "helv"


def _wrap(text: str, width: int = 88) -> list[str]:
    words = str(text or "").split()
    lines: list[str] = []
    current = ""
    for word in words:
        if len(current) + len(word) + 1 > width:
            if current:
                lines.append(current)
            current = word
        else:
            current = f"{current} {word}".strip()
    if current:
        lines.append(current)
    return lines or [""]


def _build_pdf(title: str, metrics: list[tuple[str, str]], hot_rows: list[list[str]]) -> bytes:
    try:
        import pymupdf  # type: ignore
    except Exception as exc:  # noqa: BLE001 - optional PDF dependency
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "PDF-движок не установлен на сервере (pip install pymupdf)",
        ) from exc

    font_file, font_name = _pdf_font()
    doc = pymupdf.open()
    page = doc.new_page()
    if font_file:
        page.insert_font(fontname=font_name, fontfile=font_file)

    y = 56
    page.insert_text((48, y), title, fontname=font_name, fontsize=18)
    y += 26
    page.insert_text((48, y), f"AI.Voice · отчёт сформирован {utcnow()[:16].replace('T', ' ')} UTC", fontname=font_name, fontsize=9)
    y += 28
    for label, value in metrics:
        page.insert_text((48, y), f"{label}: {value}", fontname=font_name, fontsize=11)
        y += 18
    y += 10
    page.insert_text((48, y), "Горячие лиды", fontname=font_name, fontsize=14)
    y += 22
    if not hot_rows:
        page.insert_text((48, y), "Пока нет горячих лидов.", fontname=font_name, fontsize=10)
    for row in hot_rows:
        for index, cell in enumerate(row):
            prefix = "· " if index == 0 else "   "
            for line in _wrap(f"{prefix}{cell}", 84):
                if y > 780:
                    page = doc.new_page()
                    if font_file:
                        page.insert_font(fontname=font_name, fontfile=font_file)
                    y = 56
                page.insert_text((48, y), line, fontname=font_name, fontsize=9)
                y += 13
        y += 4
    return doc.tobytes()


@router.get("/export.pdf")
async def export_pdf(
    user: dict = Depends(get_current_user), db: aiosqlite.Connection = Depends(get_db)
):
    totals = await fetchone(
        db,
        "SELECT COUNT(*) AS total, COALESCE(AVG(duration_sec), 0) AS avg_duration, "
        "COALESCE(SUM(CASE WHEN outcome = 'lead' THEN 1 ELSE 0 END), 0) AS leads, "
        "COALESCE(SUM(CASE WHEN needs_human = 1 THEN 1 ELSE 0 END), 0) AS needs_human "
        "FROM calls WHERE user_id = ? AND status = 'completed'",
        (user["id"],),
    )
    hot = await fetchall(
        db,
        "SELECT id, phone, started_at, duration_sec, outcome, summary, tags FROM calls "
        "WHERE user_id = ? AND status = 'completed' "
        "AND (outcome = 'lead' OR (',' || tags || ',') LIKE '%,hot,%') "
        "ORDER BY id DESC LIMIT 25",
        (user["id"],),
    )
    total = int(totals["total"] or 0) if totals else 0
    leads = int(totals["leads"] or 0) if totals else 0
    metrics = [
        ("Всего звонков", str(total)),
        ("Средняя длительность", f"{int(round(float(totals['avg_duration'] or 0)))} сек" if totals else "0 сек"),
        ("Горячих лидов", f"{leads} ({round((leads / total) * 100, 1) if total else 0}%)"),
        ("Требуют человека / перезвон", str(int(totals["needs_human"] or 0)) if totals else "0"),
    ]
    hot_rows = [
        [
            f"#{r['id']} · {r['phone'] or 'без номера'} · {r['started_at'][:16].replace('T', ' ')}",
            f"{summaries.OUTCOME_LABELS.get(r['outcome'] or '', '—')} · теги: {_tag_labels(_tags(r)) or '—'}",
            r["summary"] or "Резюме не сформировано.",
        ]
        for r in hot
    ]
    data = _build_pdf("AI.Voice — отчёт по звонкам", metrics, hot_rows)
    stamp = utcnow()[:10]
    return Response(
        content=data,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="ai-voice-report-{stamp}.pdf"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/knowledge")
async def get_knowledge(
    user: dict = Depends(get_current_user), db: aiosqlite.Connection = Depends(get_db)
):
    value = await get_setting(db, f"knowledge:{user['id']}", "")
    return {"knowledge": value, "max_length": KNOWLEDGE_LIMIT}


@router.put("/knowledge")
@limiter.limit("20/minute")
async def save_knowledge(
    request: Request,
    payload: KnowledgeUpdate,
    user: dict = Depends(get_current_user),
    db: aiosqlite.Connection = Depends(get_db),
):
    value = payload.knowledge.strip()[:KNOWLEDGE_LIMIT]
    await antifraud.guard(
        db, user, (value,), ip=client_ip(request), action="reports.knowledge"
    )
    await execute(
        db,
        "INSERT INTO settings(key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (f"knowledge:{user['id']}", value),
    )
    return {"ok": True, "knowledge": value, "max_length": KNOWLEDGE_LIMIT}


@router.get("/trainer")
@limiter.limit("10/hour")
async def ai_trainer(
    request: Request,
    user: dict = Depends(get_current_user),
    db: aiosqlite.Connection = Depends(get_db),
):
    """Sales trainer: why objections happen and what to say next."""
    rows = await fetchall(
        db,
        "SELECT phone, outcome, summary, transcript FROM calls "
        "WHERE user_id = ? AND status = 'completed' AND outcome IN ('refusal','callback') "
        "ORDER BY id DESC LIMIT 20",
        (user["id"],),
    )
    refused = [r for r in rows if r["outcome"] == "refusal"]
    if not rows:
        return {
            "analysis": "Пока нет отказов и перезвонов для анализа. Проведите несколько звонков — тренер разберёт причины.",
            "refused_count": 0,
            "callback_count": 0,
        }
    dialogs = []
    for row in rows[:12]:
        transcript = _load_transcript(row["transcript"])
        dialog = " | ".join(
            f"{'Клиент' if item.get('role') == 'user' else 'AI'}: {str(item.get('content') or '')[:240]}"
            for item in transcript
            if item.get("role") in {"user", "assistant"}
        )
        dialogs.append(
            f"Номер {row['phone'] or '—'}, итог {summaries.OUTCOME_LABELS.get(row['outcome'], row['outcome'])}: {dialog[:1200]}"
        )
    fallback = (
        f"Проанализировано {len(rows)} звонков, из них отказов: {len(refused)}. "
        "Типовые причины: клиент не увидел выгоду, не прозвучала цена и следующий шаг, "
        "возражение «дорого» осталось без отработки. Рекомендация: в первые 20 секунд называть "
        "конкретную выгоду, после цены сразу предлагать тест-драйв и фиксировать следующий шаг."
    )
    messages = [
        {
            "role": "system",
            "content": (
                "Ты — ИИ-тренер по продажам AI.Voice. Проанализируй отказы и перезвоны. "
                "Дай 3–5 конкретных причин и 3–5 готовых фраз для следующего звонка. "
                "Коротко, по-русски, без канцелярита, без списков длиннее одной строки."
            ),
        },
        {"role": "user", "content": "\n".join(dialogs)[:12000]},
    ]
    try:
        result = await model_router.complete(
            messages,
            model=settings.polza_model,
            temperature=0.4,
            max_tokens=700,
            reasoning="off",
            timeout=60,
        )
    except Exception as exc:  # noqa: BLE001 - trainer must not break the page
        log.warning("trainer failed: %s", type(exc).__name__)
        result = None
    analysis = result.text.strip() if result and result.text.strip() else fallback
    return {
        "analysis": analysis[:4000],
        "refused_count": len(refused),
        "callback_count": len(rows) - len(refused),
    }
