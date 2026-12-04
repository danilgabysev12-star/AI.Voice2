"""VIP Studio: unlimited template mockups and full custom landings for SUPER_ADMIN.

Access is verified through the JWT *and* the exact service phone 79241628305.
Generation uses the single main model deepseek/deepseek-v4.1-flash-1017.
"""
from __future__ import annotations

import logging
import re
import secrets

import aiosqlite
from fastapi import APIRouter, Depends, HTTPException, Request, status

from ..catalog import VIP_SITE_PROMPT
from ..config import settings
from ..db import audit, execute, fetchall, fetchone, get_db, get_setting, utcnow
from ..deps import require_admin
from ..ratelimit import limiter
from ..schemas import VipGenerateRequest
from ..security import client_ip
from ..services import mockup, model_router

log = logging.getLogger("aivoice.vip")
router = APIRouter(prefix="/api/vip", tags=["vip"])

MAX_HTML = 260_000
_SCRIPT_RE = re.compile(r"(?is)<script\b.*?>.*?</script\s*>")
_EVENT_RE = re.compile(r"(?is)\son[a-z]+\s*=\s*(\"[^\"]*\"|'[^']*'|[^\s>]+)")
_JS_URL_RE = re.compile(r"(?i)javascript\s*:")


def _vip_user(user: dict = Depends(require_admin)) -> dict:
    if user.get("phone") != settings.superadmin_phone:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "VIP-Студия доступна только владельцу платформы")
    return user


def sanitize_html(raw: str) -> str:
    html = _SCRIPT_RE.sub("", raw or "")
    html = _EVENT_RE.sub("", html)
    html = _JS_URL_RE.sub("", html)
    html = html.strip()
    if not html:
        raise ValueError("Пустой HTML")
    if len(html) > MAX_HTML:
        html = html[:MAX_HTML]
    lowered = html.lower()
    if "<html" not in lowered:
        html = (
            "<!DOCTYPE html><html lang=\"ru\"><head><meta charset=\"utf-8\">"
            "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
            f"<title>AI.Voice</title></head><body>{html}</body></html>"
        )
    return html


def extract_html(text: str) -> str:
    value = (text or "").strip()
    if value.startswith("```"):
        value = re.sub(r"^```[a-zA-Z]*\s*", "", value)
        value = re.sub(r"\s*```$", "", value)
    lower = value.lower()
    start = lower.find("<!doctype")
    if start < 0:
        start = lower.find("<html")
    if start > 0:
        value = value[start:]
    return sanitize_html(value)


@router.get("/status")
async def vip_status(
    user: dict = Depends(_vip_user), db: aiosqlite.Connection = Depends(get_db)
):
    rotated_at = await get_setting(db, "admin_password_rotated_at", "")
    return {
        "unlimited": True,
        "model": settings.polza_model,
        "phone": user["phone"],
        "password_rotated_at": rotated_at,
        "password_file": str(settings.admin_password_file),
        "telegram_configured": bool(settings.telegram_bot_token and settings.admin_telegram_id),
    }


@router.get("/projects")
async def list_projects(
    user: dict = Depends(_vip_user), db: aiosqlite.Connection = Depends(get_db)
):
    rows = await fetchall(
        db,
        "SELECT id, kind, title, brief, created_at FROM vip_projects WHERE user_id = ? "
        "ORDER BY created_at DESC LIMIT 50",
        (user["id"],),
    )
    return {"projects": [dict(r) for r in rows]}


@router.get("/projects/{project_id}")
async def get_project(
    project_id: str,
    user: dict = Depends(_vip_user),
    db: aiosqlite.Connection = Depends(get_db),
):
    row = await fetchone(
        db, "SELECT * FROM vip_projects WHERE id = ? AND user_id = ?", (project_id, user["id"])
    )
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Проект не найден")
    return dict(row)


@router.post("/generate")
@limiter.limit("30/hour")
async def generate(
    request: Request,
    payload: VipGenerateRequest,
    user: dict = Depends(_vip_user),
    db: aiosqlite.Connection = Depends(get_db),
):
    html = ""
    title = payload.business_name
    source = "polza"

    if payload.kind == "mockup":
        result = mockup.generate(payload.business_name, payload.niche, payload.accent)
        html = result["html"]
        title = result["title"]
        source = "template"
    else:
        brief = payload.brief or (
            f"Бизнес: {payload.business_name}. Ниша: {payload.niche}. "
            "Нужен продающий лендинг с тарифами и формой заявки."
        )
        messages = [
            {"role": "system", "content": VIP_SITE_PROMPT},
            {
                "role": "user",
                "content": (
                    f"Сделай сайт для бизнеса «{payload.business_name}».\n"
                    f"Акцентный цвет: {payload.accent}.\nБриф: {brief}\n"
                    "Верни только готовый HTML-документ."
                ),
            },
        ]
        completion = await model_router.complete(
            messages,
            model=settings.polza_model,
            temperature=0.7,
            max_tokens=12000,
            timeout=180,
            reasoning="off",
        )
        if completion and completion.text:
            try:
                html = extract_html(completion.text)
            except ValueError:
                html = ""
        if not html:
            # Honest fallback: a clean template landing instead of a broken page.
            result = mockup.generate(payload.business_name, payload.niche, payload.accent)
            html = result["html"]
            source = "template_fallback"
            title = f"{payload.business_name} — лендинг (шаблон)"

    project_id = secrets.token_urlsafe(12)
    await execute(
        db,
        "INSERT INTO vip_projects(id, user_id, kind, title, brief, html, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (project_id, user["id"], payload.kind, title[:120], payload.brief[:2000], html, utcnow()),
    )
    await audit(
        db, user["id"], "vip.generate", f"kind={payload.kind} source={source}", client_ip(request)
    )
    return {
        "id": project_id,
        "kind": payload.kind,
        "title": title,
        "html": html,
        "source": source,
        "unlimited": True,
        "note": "VIP-Студия: бесплатная безлимитная генерация для владельца платформы.",
    }
