"""Login / logout with a simple in-memory rate limit."""

from __future__ import annotations

import time
from collections import defaultdict

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db.base import get_db
from ..db.models import User
from ..runtime import rt
from ..security import SESSION_MAX_AGE, verify_password
from .common import render

router = APIRouter()

_attempts: dict[str, list[float]] = defaultdict(list)
MAX_ATTEMPTS = 5
WINDOW = 60.0


def _client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for")
    if fwd:
        return fwd.split(",")[0].strip()
    return request.client.host if request.client else "?"


def _rate_limited(ip: str) -> bool:
    now = time.monotonic()
    hits = [t for t in _attempts[ip] if now - t < WINDOW]
    _attempts[ip] = hits
    return len(hits) >= MAX_ATTEMPTS


@router.get("/login")
def login_form(request: Request, next: str = "/"):
    if request.state.user:
        return RedirectResponse("/", status_code=303)
    return render(request, "login.html", next=next, error=None)


@router.post("/login")
def login(
    request: Request,
    username: str = Form(...),
    password: str = Form(...),
    next: str = Form("/"),
    db: Session = Depends(get_db),
):
    ip = _client_ip(request)
    if _rate_limited(ip):
        return render(
            request, "login.html", next=next, error="Too many attempts, wait a minute.", status_code=429
        )
    user = db.execute(select(User).where(User.username == username.strip())).scalar_one_or_none()
    if user is None or not verify_password(user.password_hash, password):
        _attempts[ip].append(time.monotonic())
        return render(
            request, "login.html", next=next, error="Invalid username or password.", status_code=401
        )
    _attempts.pop(ip, None)
    target = next if next.startswith("/") and not next.startswith("//") else "/"
    resp = RedirectResponse(target, status_code=303)
    resp.set_cookie(
        "pt_session",
        rt.crypto.sign_session(user.id),
        max_age=SESSION_MAX_AGE,
        httponly=True,
        samesite="lax",
        secure=request.url.scheme == "https",
    )
    return resp


@router.post("/logout")
def logout():
    resp = RedirectResponse("/login", status_code=303)
    resp.delete_cookie("pt_session")
    return resp
