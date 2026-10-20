"""Templates, flash messages and small helpers shared by the routers."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

from fastapi import Request
from fastapi.responses import RedirectResponse, Response
from fastapi.templating import Jinja2Templates

from .. import __version__
from ..runtime import rt

TEMPLATES_DIR = Path(__file__).parent / "templates"
STATIC_DIR = Path(__file__).parent / "static"

templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

FLASH_COOKIE = "pt_flash"


def _human_size(n: int | float | None) -> str:
    if not n:
        return "0 B"
    n = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.1f} {unit}" if unit not in ("B",) else f"{int(n)} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def _human_duration(seconds: int | float | None) -> str:
    if not seconds:
        return ""
    seconds = int(seconds)
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def _ago(dt: datetime | None) -> str:
    if not dt:
        return "never"
    delta = datetime.now() - dt
    secs = int(delta.total_seconds())
    if secs < 0:
        secs = -secs
        suffix = "from now"
    else:
        suffix = "ago"
    if secs < 60:
        return f"{secs}s {suffix}"
    if secs < 3600:
        return f"{secs // 60}m {suffix}"
    if secs < 86400:
        return f"{secs // 3600}h {suffix}"
    return f"{secs // 86400}d {suffix}"


templates.env.filters["size"] = _human_size
templates.env.filters["duration"] = _human_duration
templates.env.filters["ago"] = _ago
templates.env.globals["version"] = __version__


def render(request: Request, name: str, status_code: int = 200, **ctx) -> Response:
    ctx.setdefault("request", request)
    ctx.setdefault("flash", getattr(request.state, "flash", None))
    ctx.setdefault("user", getattr(request.state, "user", None))
    ctx["progress"] = rt.progress
    return templates.TemplateResponse(request, name, ctx, status_code=status_code)


def redirect(
    url: str, flash: str | None = None, level: str = "info", status_code: int = 303
) -> RedirectResponse:
    resp = RedirectResponse(url, status_code=status_code)
    if flash:
        set_flash(resp, flash, level)
    return resp


def set_flash(resp: Response, message: str, level: str = "info") -> None:
    resp.set_cookie(
        FLASH_COOKIE,
        quote(json.dumps({"message": message, "level": level})),
        max_age=60,
        samesite="lax",
        httponly=True,
    )


def hx_redirect(url: str, flash: str | None = None, level: str = "info") -> Response:
    """Redirect that also works for HTMX requests."""
    resp = Response(status_code=204)
    resp.headers["HX-Redirect"] = url
    if flash:
        set_flash(resp, flash, level)
    return resp


def is_htmx(request: Request) -> bool:
    return request.headers.get("HX-Request") == "true"


def form_bool(value: str | None) -> bool:
    return value in ("1", "on", "true", "yes")


def form_int(value: str | None, default: int | None = None) -> int | None:
    if value is None or value.strip() == "":
        return default
    try:
        return int(value)
    except ValueError:
        return default
