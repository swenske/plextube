"""ntfy notifications."""

from __future__ import annotations

import logging

import httpx

from ..settings_store import AppSettings

log = logging.getLogger("plextube.notify")


def ntfy(
    settings: AppSettings,
    title: str,
    message: str,
    tags: str = "",
    click: str | None = None,
    priority: int = 3,
) -> bool:
    if not settings.ntfy_configured:
        return False
    url = f"{settings.ntfy_url.rstrip('/')}/{settings.ntfy_topic.strip('/')}"
    headers = {"Title": title.encode("utf-8").decode("latin-1", "replace"), "Priority": str(priority)}
    if tags:
        headers["Tags"] = tags
    if click:
        headers["Click"] = click
    if settings.ntfy_token:
        headers["Authorization"] = f"Bearer {settings.ntfy_token}"
    try:
        resp = httpx.post(url, content=message.encode("utf-8"), headers=headers, timeout=10)
        resp.raise_for_status()
        return True
    except httpx.HTTPError as exc:
        log.warning("ntfy failed: %s", exc)
        return False
