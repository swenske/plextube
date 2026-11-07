from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, Form, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..db.base import get_db
from ..db.models import BackfillMode, Channel, Video, VideoStatus
from ..runtime import rt
from ..services import filters, library, naming
from ..services.jobs import enqueue_check, enqueue_plex_cleanup, enqueue_plex_sync
from ..services.youtube import SourceInfo, YoutubeError
from ..settings_store import load_settings
from .common import form_bool, form_int, hx_redirect, redirect, render
from .play import play_links

router = APIRouter(prefix="/channels")


def _channel_rows(db: Session) -> list[dict]:
    counts = {
        (cid, status): n
        for cid, status, n in db.execute(
            select(Video.channel_id, Video.status, func.count()).group_by(Video.channel_id, Video.status)
        )
    }
    sizes = dict(
        db.execute(
            select(Video.channel_id, func.sum(Video.size))
            .where(Video.status == VideoStatus.DONE)
            .group_by(Video.channel_id)
        ).all()
    )
    rows = []
    for c in db.execute(select(Channel).order_by(Channel.name)).scalars():
        rows.append(
            {
                "c": c,
                "done": counts.get((c.id, VideoStatus.DONE), 0),
                "pending": counts.get((c.id, VideoStatus.NEW), 0)
                + counts.get((c.id, VideoStatus.QUEUED), 0)
                + counts.get((c.id, VideoStatus.DOWNLOADING), 0),
                "failed": counts.get((c.id, VideoStatus.FAILED), 0),
                "size": sizes.get(c.id) or 0,
            }
        )
    return rows


@router.get("")
def list_channels(request: Request, q: str = "", db: Session = Depends(get_db)):
    rows = _channel_rows(db)
    total = len(rows)
    needle = q.strip().lower()
    if needle:
        rows = [
            r
            for r in rows
            if needle in r["c"].name.lower()
            or needle in (r["c"].handle or "").lower()
            or needle in r["c"].youtube_id.lower()
        ]
    return render(request, "channels.html", rows=rows, q=q, total=total)


@router.get("/new")
def new_form(request: Request, db: Session = Depends(get_db)):
    return render(request, "channel_new.html", app=load_settings(db), info=None, url="", error=None)


@router.post("/resolve")
def resolve(request: Request, url: str = Form(...), db: Session = Depends(get_db)):
    app = load_settings(db)
    try:
        info = rt.youtube(app).resolve_source(url)
        error = None
        existing = db.execute(
            select(Channel).where(Channel.youtube_id == info.youtube_id)
        ).scalar_one_or_none()
        if existing:
            error = f"Already added as '{existing.name}'."
    except YoutubeError as exc:
        info, error = None, str(exc)
    return render(request, "partials/channel_resolved.html", app=app, info=info, url=url, error=error)


def _apply_form(c: Channel, form: dict, app) -> list[str]:
    """Copy the options form into `c`; returns what is wrong with it."""
    c.name = naming.channel_folder(form.get("name") or c.name)
    c.enabled = form_bool(form.get("enabled"))
    c.include_streams = form_bool(form.get("include_streams"))
    c.include_shorts = form_bool(form.get("include_shorts"))
    c.max_height = form_int(form.get("max_height"))
    pref = form.get("prefer_h264", "")
    c.prefer_h264 = None if pref == "" else form_bool(pref)
    sb = form.get("sponsorblock", "")
    c.sponsorblock = None if sb == "" else form_bool(sb)
    langs = (form.get("subtitles_langs") or "").strip()
    c.subtitles_langs = langs or None
    c.keep_last_n = form_int(form.get("keep_last_n"))
    c.delete_after_watched_days = form_int(form.get("delete_after_watched_days"))
    problems = []
    for key, label in (("title_include", "Download only"), ("title_exclude", "Skip")):
        problems += [f"{label}: invalid regular expression {e}" for e in filters.errors(form.get(key))]
        setattr(c, key, filters.normalize(form.get(key)))
    return problems


@router.post("")
async def create(request: Request, db: Session = Depends(get_db)):
    form = dict(await request.form())
    app = load_settings(db)
    youtube_id = (form.get("youtube_id") or "").strip()
    if not youtube_id:
        return redirect("/channels/new", "Resolve the URL first.", "error")
    if db.execute(select(Channel).where(Channel.youtube_id == youtube_id)).scalar_one_or_none():
        return redirect("/channels", "This channel is already present.", "error")
    info = SourceInfo(
        kind=form.get("kind") or "channel",
        youtube_id=youtube_id,
        name=form.get("name") or youtube_id,
        handle=form.get("handle") or None,
        description=form.get("description") or None,
        avatar_url=form.get("avatar_url") or None,
        url=form.get("url") or "",
    )
    c = _channel_from_info(info, db)
    form.setdefault("enabled", "on")
    problems = _apply_form(c, form, app)
    if problems:
        return render(
            request,
            "channel_new.html",
            app=app,
            info=info,
            url=info.url,
            error=" ".join(problems),
            draft=c,
            status_code=400,
        )
    mode = form.get("backfill_mode") or BackfillMode.LAST_N
    c.backfill_mode = mode
    if mode == BackfillMode.LAST_N:
        c.backfill_value = str(form_int(form.get("backfill_n"), app.default_backfill_n))
    elif mode == BackfillMode.SINCE:
        try:
            c.backfill_value = date.fromisoformat(form.get("backfill_since") or "").isoformat()
        except ValueError:
            return redirect("/channels/new", "Invalid date for the backfill.", "error")
    else:
        c.backfill_value = None
    db.add(c)
    db.flush()
    enqueue_check(db, c, backfill=True, priority=4)
    db.commit()
    return redirect(f"/channels/{c.id}", f"Channel '{c.name}' added, first check queued.")


@router.get("/import")
def import_form(request: Request, db: Session = Depends(get_db)):
    return render(request, "channel_import.html", app=load_settings(db), results=None)


@router.post("/import")
def import_channels(
    request: Request, urls: str = Form(...), backfill_n: str = Form("5"), db: Session = Depends(get_db)
):
    app = load_settings(db)
    yt = rt.youtube(app)
    results = []
    n = form_int(backfill_n, app.default_backfill_n) or 0
    for line in urls.splitlines():
        url = line.strip()
        if not url or url.startswith("#"):
            continue
        try:
            info = yt.resolve_source(url)
        except YoutubeError as exc:
            results.append((url, None, f"error: {exc}"))
            continue
        if db.execute(select(Channel).where(Channel.youtube_id == info.youtube_id)).scalar_one_or_none():
            results.append((url, info.name, "already present"))
            continue
        c = _channel_from_info(info, db)
        c.backfill_mode = BackfillMode.LAST_N if n > 0 else BackfillMode.ALL
        c.backfill_value = str(n)
        db.add(c)
        db.flush()
        enqueue_check(db, c, backfill=True)
        results.append((url, c.name, "added"))
    db.commit()
    return render(request, "channel_import.html", app=app, results=results)


@router.get("/{channel_id}")
def detail(request: Request, channel_id: int, status: str = "", db: Session = Depends(get_db)):
    c = db.get(Channel, channel_id)
    if c is None:
        return redirect("/channels", "Channel not found.", "error")
    q = select(Video).where(Video.channel_id == c.id)
    if status:
        q = q.where(Video.status == status)
    videos = (
        db.execute(q.order_by(Video.season.desc(), Video.episode.desc(), Video.id.desc())).scalars().all()
    )
    counts = dict(
        db.execute(
            select(Video.status, func.count()).where(Video.channel_id == c.id).group_by(Video.status)
        ).all()
    )
    size = db.execute(
        select(func.sum(Video.size)).where(Video.channel_id == c.id, Video.status == VideoStatus.DONE)
    ).scalar()
    return render(
        request,
        "channel_detail.html",
        c=c,
        videos=videos,
        counts=counts,
        status=status,
        size=size or 0,
        folder=library.channel_dir(rt.media_dir, c),
        plays=play_links(db, load_settings(db), videos),
    )


@router.get("/{channel_id}/edit")
def edit_form(request: Request, channel_id: int, db: Session = Depends(get_db)):
    c = db.get(Channel, channel_id)
    if c is None:
        return redirect("/channels", "Channel not found.", "error")
    return render(request, "channel_edit.html", c=c, app=load_settings(db))


@router.post("/{channel_id}/edit")
async def edit(request: Request, channel_id: int, db: Session = Depends(get_db)):
    c = db.get(Channel, channel_id)
    if c is None:
        return redirect("/channels", "Channel not found.", "error")
    form = dict(await request.form())
    old_name = c.name
    old_filters = (c.title_include, c.title_exclude)
    app = load_settings(db)
    problems = _apply_form(c, form, app)
    if problems:
        resp = render(request, "channel_edit.html", c=c, app=app, error=" ".join(problems), status_code=400)
        db.rollback()  # the page shows what was typed, the channel keeps its saved options
        return resp
    if c.name != old_name:
        old_dir = rt.media_dir / naming.channel_folder(old_name)
        new_dir = library.channel_dir(rt.media_dir, c)
        if old_dir.exists() and not new_dir.exists():
            old_dir.rename(new_dir)
            for v in c.videos:
                if v.file_path and v.file_path.startswith(naming.channel_folder(old_name) + "/"):
                    v.file_path = (
                        naming.channel_folder(c.name) + v.file_path[len(naming.channel_folder(old_name)) :]
                    )
        enqueue_plex_sync(db, c)
    message = "Channel updated."
    if (c.title_include, c.title_exclude) != old_filters:
        done = filters.reapply(db, c)
        if done.released:
            enqueue_check(db, c, priority=3)
        message += _filters_message(done)
    db.commit()
    return redirect(f"/channels/{c.id}", message)


def _filters_message(done: filters.Reapplied) -> str:
    parts = []
    if done.ignored:
        parts.append(f"{done.ignored} waiting video(s) now ignored")
    if done.restored:
        parts.append(f"{done.restored} queued again")
    if done.released:
        parts.append(f"{done.released} released, a check is queued to look at them again")
    return f" Title filters: {', '.join(parts)}." if parts else ""


@router.post("/{channel_id}/check")
def check(channel_id: int, db: Session = Depends(get_db)):
    c = db.get(Channel, channel_id)
    if c:
        enqueue_check(db, c, priority=3)
        db.commit()
    return hx_redirect(f"/channels/{channel_id}", "Check queued.")


@router.post("/{channel_id}/sync")
def sync(channel_id: int, db: Session = Depends(get_db)):
    c = db.get(Channel, channel_id)
    if c:
        enqueue_plex_sync(db, c)
        db.commit()
    return hx_redirect(f"/channels/{channel_id}", "Plex sync queued.")


@router.post("/{channel_id}/toggle")
def toggle(channel_id: int, db: Session = Depends(get_db)):
    c = db.get(Channel, channel_id)
    if c:
        c.enabled = not c.enabled
        db.commit()
    return hx_redirect("/channels")


@router.post("/{channel_id}/delete")
def delete(channel_id: int, delete_files: str = Form(""), db: Session = Depends(get_db)):
    c = db.get(Channel, channel_id)
    if c is None:
        return redirect("/channels", "Channel not found.", "error")
    name = c.name
    if form_bool(delete_files):
        import shutil

        shutil.rmtree(library.channel_dir(rt.media_dir, c), ignore_errors=True)
        enqueue_plex_cleanup(db)
    db.delete(c)
    db.commit()
    return redirect(
        "/channels", f"Channel '{name}' removed{' with its files' if form_bool(delete_files) else ''}."
    )


def _channel_from_info(info: SourceInfo, db: Session) -> Channel:
    name = naming.channel_folder(info.name)
    base = name
    i = 2
    while db.execute(select(Channel).where(Channel.name == name)).scalar_one_or_none():
        name = f"{base} ({i})"
        i += 1
    return Channel(
        url=info.url,
        kind=info.kind,
        youtube_id=info.youtube_id,
        handle=info.handle,
        name=name,
        description=info.description,
        avatar_url=info.avatar_url,
    )
