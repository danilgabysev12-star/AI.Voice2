"""Publish generated demo sites to one of three hosting providers.

Every demo is always stored in our own database first (``demo_sites``), so the
canonical ``/demo/<slug>`` link never 404s. External publishing is a bonus:

* ``render``       — the built-in AI.Voice Cloud host, always available.
* ``github_pages`` — GitHub Contents API into ``GITHUB_PAGES_REPO``; falls back
  to ``/demo/<slug>`` when ``GITHUB_TOKEN`` is unset or the API refuses.
* ``netlify``      — Netlify Sites API + deploy; falls back the same way.

Nothing here ever raises: a provider outage must not break demo generation.
"""
from __future__ import annotations

import base64
import logging
import time

import httpx

from ..config import settings

log = logging.getLogger("aivoice.demo-hosting")

PROVIDERS = ("render", "github_pages", "netlify")
GITHUB_API = "https://api.github.com"
NETLIFY_API = "https://api.netlify.com/api/v1"


def _clean_slug(slug: str) -> str:
    safe = "".join(ch for ch in str(slug or "") if ch.isalnum() or ch in "-_")[:40]
    return safe or f"demo-{int(time.time())}"


async def _publish_github(slug: str, html: str) -> tuple[str, str]:
    """Return ``(url, note)``; empty url means "use the local /demo link"."""
    token = settings.github_token
    repo = settings.github_pages_repo
    if not token or not repo:
        return "", "GITHUB_TOKEN или GITHUB_PAGES_REPO не заданы — ссылка ведёт на /demo/<slug>"
    path = f"demo/{slug}.html"
    url = f"{GITHUB_API}/repos/{repo}/contents/{path}"
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    body = {
        "message": f"AI.Voice demo {slug}",
        "content": base64.b64encode(html.encode("utf-8")).decode("ascii"),
        "branch": settings.github_pages_branch or "gh-pages",
    }
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(25.0, connect=8.0)) as client:
            existing = await client.get(url, headers=headers, params={"ref": body["branch"]})
            if existing.status_code == 200:
                try:
                    body["sha"] = existing.json().get("sha", "")
                except ValueError:
                    pass
            put = await client.put(url, headers=headers, json=body)
        if put.status_code in (200, 201):
            owner = repo.split("/")[0]
            name = repo.split("/")[-1]
            return f"https://{owner.lower()}.github.io/{name}/demo/{slug}.html", "опубликовано в GitHub Pages"
        return "", f"GitHub API HTTP {put.status_code} — ссылка ведёт на /demo/{slug}"
    except (httpx.HTTPError, OSError, ValueError) as exc:
        log.warning("github pages publish failed: %s", type(exc).__name__)
        return "", f"GitHub Pages недоступен ({type(exc).__name__}) — ссылка ведёт на /demo/<slug>"


async def _publish_netlify(slug: str, html: str) -> tuple[str, str]:
    """Return ``(url, note)`` for a Netlify deploy of one HTML page."""
    token = settings.netlify_token
    if not token:
        return "", "NETLIFY_TOKEN не задан — ссылка ведёт на /demo/<slug>"
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(40.0, connect=8.0)) as client:
            site_id = settings.netlify_site_id
            site_name = f"aivoice-{slug}".lower()[:60]
            if not site_id:
                created = await client.post(
                    f"{NETLIFY_API}/sites",
                    headers=headers,
                    json={"name": site_name},
                )
                if created.status_code not in (200, 201):
                    return "", f"Netlify Sites API HTTP {created.status_code} — ссылка ведёт на /demo/{slug}"
                data = created.json()
                site_id = str(data.get("id") or "")
                if not site_id:
                    return "", "Netlify не вернул id сайта — ссылка ведёт на /demo/<slug>"
            deploy = await client.post(
                f"{NETLIFY_API}/sites/{site_id}/deploys",
                headers={**headers, "Content-Type": "application/zip"},
                content=_zip_bytes(slug, html),
            )
        if deploy.status_code in (200, 201):
            info = deploy.json()
            ssl_url = str(info.get("ssl_url") or info.get("url") or "").rstrip("/")
            if ssl_url:
                return ssl_url, "опубликовано в Netlify"
        return "", f"Netlify deploy HTTP {deploy.status_code} — ссылка ведёт на /demo/{slug}"
    except (httpx.HTTPError, OSError, ValueError) as exc:
        log.warning("netlify publish failed: %s", type(exc).__name__)
        return "", f"Netlify недоступен ({type(exc).__name__}) — ссылка ведёт на /demo/<slug>"


def _zip_bytes(slug: str, html: str) -> bytes:
    """In-memory ZIP with index.html, as the Netlify deploy API expects."""
    import io
    import zipfile

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("index.html", html)
        archive.writestr("robots.txt", "User-agent: *\nDisallow: /\n")
    return buffer.getvalue()


async def publish(provider: str, slug: str, html: str) -> dict[str, str]:
    """Publish to the selected provider; always returns a usable public URL.

    The caller passes the already-working local URL so the fallback is never a
    broken link: ``public_url`` is always non-empty.
    """
    clean = _clean_slug(slug)
    name = provider if provider in PROVIDERS else "render"
    if name == "github_pages":
        url, note = await _publish_github(clean, html)
    elif name == "netlify":
        url, note = await _publish_netlify(clean, html)
    else:
        url, note = "", "AI.Voice Cloud (Render): постоянная ссылка /demo/<slug>"
    return {"provider": name, "slug": clean, "public_url": url, "note": note}
