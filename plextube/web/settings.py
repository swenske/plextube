from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db.base import get_db
from ..db.models import PlexServer, User
from ..runtime import rt
from ..security import hash_password, verify_password
from ..services.notify import ntfy
from ..services.plex import PlexClient, PlexError
from ..settings_store import (
    FIELD_TYPES,
    IP_FAMILIES,
    PLAY_APP_LINKS,
    coerce,
    load_settings,
    save_settings,
)
from .common import form_bool, redirect, render

router = APIRouter(prefix="/settings")

DEFAULT_PATH_PREFIX = "/media"


def _page(request: Request, db: Session, **extra):
    servers = db.execute(select(PlexServer).order_by(PlexServer.name)).scalars().all()
    return render(
        request,
        "settings.html",
        app=load_settings(db),
        servers=servers,
        cookies=rt.cookies_path.exists(),
        default_prefix=DEFAULT_PATH_PREFIX,
        media_dir=str(rt.media_dir),
        bgutil=rt.settings.bgutil_url,
        play_app_links=PLAY_APP_LINKS,
        **extra,
    )


@router.get("")
def settings_page(request: Request, db: Session = Depends(get_db)):
    return _page(request, db)


@router.post("")
async def save(request: Request, db: Session = Depends(get_db)):
    form = dict(await request.form())
    current = load_settings(db)
    values = {}
    for key, typ in FIELD_TYPES.items():
        if typ in ("bool", bool):
            if f"_present_{key}" in form or key in form:
                values[key] = coerce(key, form.get(key), current)
        elif key in form:
            try:
                values[key] = coerce(key, form.get(key), current)
            except ValueError:
                return redirect("/settings", f"Invalid value for {key}.", "error")
    if "check_interval_minutes" in values:
        values["check_interval_minutes"] = max(5, values["check_interval_minutes"])
    if "download_concurrency" in values:
        values["download_concurrency"] = min(4, max(1, values["download_concurrency"]))
    if values.get("ip_family", "auto") not in IP_FAMILIES:
        return redirect("/settings", "Invalid value for ip_family.", "error")
    if values.get("play_app_links", "ios") not in PLAY_APP_LINKS:
        return redirect("/settings", "Invalid value for play_app_links.", "error")
    if values.get("play_server_id") and db.get(PlexServer, values["play_server_id"]) is None:
        return redirect("/settings", "Unknown Plex server for the play button.", "error")
    app = save_settings(db, values)
    db.commit()
    if rt.scheduler:
        rt.scheduler.apply(app)
    return redirect("/settings", "Settings saved.")


@router.post("/ntfy/test")
def ntfy_test(db: Session = Depends(get_db)):
    app = load_settings(db)
    if not app.ntfy_configured:
        return redirect("/settings", "Set the ntfy URL and topic first.", "warning")
    ok = ntfy(app, "plextube", "Test notification", tags="white_check_mark")
    return redirect(
        "/settings", "ntfy test sent." if ok else "ntfy test failed, see logs.", "info" if ok else "error"
    )


# ----- Plex servers ------------------------------------------------------------------------------


@router.post("/plex")
def plex_add(
    name: str = Form(...),
    url: str = Form(...),
    token: str = Form(...),
    section_title: str = Form("YouTube"),
    path_prefix: str = Form(DEFAULT_PATH_PREFIX),
    db: Session = Depends(get_db),
):
    name = name.strip()
    if db.execute(select(PlexServer).where(PlexServer.name == name)).scalar_one_or_none():
        return redirect("/settings", "A server with this name exists.", "error")
    srv = PlexServer(
        name=name,
        url=url.strip().rstrip("/"),
        token_enc=rt.crypto.encrypt(token.strip()),
        section_title=section_title.strip() or "YouTube",
        path_prefix=path_prefix.strip().rstrip("/") or DEFAULT_PATH_PREFIX,
    )
    db.add(srv)
    db.flush()
    msg = _test(srv)
    db.commit()
    return redirect("/settings", f"Server '{name}' added. {msg}")


@router.post("/plex/{server_id}/edit")
def plex_edit(
    server_id: int,
    url: str = Form(...),
    token: str = Form(""),
    section_title: str = Form("YouTube"),
    path_prefix: str = Form(DEFAULT_PATH_PREFIX),
    enabled: str = Form(""),
    db: Session = Depends(get_db),
):
    srv = db.get(PlexServer, server_id)
    if srv is None:
        return redirect("/settings", "Server not found.", "error")
    srv.url = url.strip().rstrip("/")
    if token.strip():
        srv.token_enc = rt.crypto.encrypt(token.strip())
    if srv.section_title != section_title.strip():
        srv.section_id = None
    srv.section_title = section_title.strip() or "YouTube"
    srv.path_prefix = path_prefix.strip().rstrip("/") or DEFAULT_PATH_PREFIX
    srv.enabled = form_bool(enabled)
    msg = _test(srv)
    db.commit()
    return redirect("/settings", f"Server '{srv.name}' updated. {msg}")


@router.post("/plex/{server_id}/test")
def plex_test(server_id: int, db: Session = Depends(get_db)):
    srv = db.get(PlexServer, server_id)
    if srv is None:
        return redirect("/settings", "Server not found.", "error")
    msg = _test(srv)
    db.commit()
    return redirect("/settings", msg, "info" if srv.last_error is None else "error")


@router.post("/plex/{server_id}/delete")
def plex_delete(server_id: int, db: Session = Depends(get_db)):
    srv = db.get(PlexServer, server_id)
    if srv:
        db.delete(srv)
        if load_settings(db).play_server_id == server_id:
            save_settings(db, {"play_server_id": 0})
        db.commit()
    return redirect("/settings", "Server removed.")


def _test(srv: PlexServer) -> str:
    from datetime import datetime

    try:
        with PlexClient(srv.url, rt.crypto.decrypt(srv.token_enc), timeout=15) as client:
            ident = client.identity()
            srv.machine_identifier = ident["machineIdentifier"]
            srv.version = ident["version"]
            section = client.find_section(srv.section_title)
            if section is None:
                titles = ", ".join(s.title for s in client.sections()) or "none"
                srv.section_id = None
                srv.last_error = f"library '{srv.section_title}' not found (libraries: {titles})"
                return f"Connected to Plex {srv.version}, but {srv.last_error}."
            srv.section_id = section.key
            srv.last_ok = datetime.now()
            srv.last_error = None
            locs = ", ".join(section.locations)
            hint = ""
            if section.locations and not any(loc.rstrip("/") == srv.path_prefix for loc in section.locations):
                hint = f" Note: library path(s) {locs} differ from the configured prefix {srv.path_prefix}."
            return f"OK: Plex {srv.version}, library '{section.title}' (id {section.key}, {locs}).{hint}"
    except (PlexError, ValueError) as exc:
        srv.last_error = str(exc)[:500]
        return f"Connection failed: {exc}"


# ----- cookies -----------------------------------------------------------------------------------


@router.post("/cookies")
async def cookies_upload(file: UploadFile = File(...), db: Session = Depends(get_db)):
    data = await file.read()
    if not data.startswith(b"# Netscape HTTP Cookie File") and b"\t" not in data[:2000]:
        return redirect("/settings", "This does not look like a Netscape cookies.txt file.", "error")
    rt.cookies_path.write_bytes(data)
    rt.cookies_path.chmod(0o600)
    save_settings(db, {"cookies_enabled": True})
    db.commit()
    return redirect("/settings", "cookies.txt stored and enabled.")


@router.post("/cookies/delete")
def cookies_delete(db: Session = Depends(get_db)):
    if rt.cookies_path.exists():
        rt.cookies_path.unlink()
    save_settings(db, {"cookies_enabled": False})
    db.commit()
    return redirect("/settings", "cookies.txt removed.")


# ----- password ----------------------------------------------------------------------------------


@router.post("/password")
def change_password(
    request: Request,
    current: str = Form(...),
    new: str = Form(...),
    confirm: str = Form(...),
    db: Session = Depends(get_db),
):
    user = db.get(User, request.state.user["id"])
    if not verify_password(user.password_hash, current):
        return redirect("/settings", "Current password is wrong.", "error")
    if len(new) < 8:
        return redirect("/settings", "New password must be at least 8 characters.", "error")
    if new != confirm:
        return redirect("/settings", "Passwords do not match.", "error")
    user.password_hash = hash_password(new)
    db.commit()
    return redirect("/settings", "Password changed.")
