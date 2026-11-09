from __future__ import annotations

from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..db.base import get_db
from ..db.models import Channel, Job, JobStatus, PlexServer, Video, VideoStatus
from ..runtime import rt
from ..services import library
from ..services.youtube import YoutubeService
from ..settings_store import load_settings
from .common import render
from .play import play_links

router = APIRouter()


def _stats(db: Session) -> dict:
    jobs = dict(db.execute(select(Job.status, func.count()).group_by(Job.status)).all())
    videos = dict(db.execute(select(Video.status, func.count()).group_by(Video.status)).all())
    size = db.execute(select(func.sum(Video.size)).where(Video.status == VideoStatus.DONE)).scalar() or 0
    running = (
        db.execute(select(Job).where(Job.status == JobStatus.RUNNING).order_by(Job.started_at))
        .scalars()
        .all()
    )
    queued = (
        db.execute(select(func.count()).select_from(Job).where(Job.status == JobStatus.QUEUED)).scalar() or 0
    )
    recent = (
        db.execute(
            select(Video)
            .where(Video.status == VideoStatus.DONE)
            .order_by(Video.downloaded_at.desc())
            .limit(12)
        )
        .scalars()
        .all()
    )
    failed = (
        db.execute(select(Video).where(Video.status == VideoStatus.FAILED).order_by(Video.id.desc()).limit(8))
        .scalars()
        .all()
    )
    since = datetime.now() - timedelta(days=1)
    failed_jobs = (
        db.execute(
            select(Job)
            .where(Job.status == JobStatus.FAILED, Job.finished_at >= since)
            .order_by(Job.id.desc())
            .limit(8)
        )
        .scalars()
        .all()
    )
    channels_err = db.execute(select(Channel).where(Channel.last_error.is_not(None))).scalars().all()
    servers = db.execute(select(PlexServer)).scalars().all()
    return {
        "jobs": jobs,
        "videos": videos,
        "size": size,
        "running": running,
        "queued": queued,
        "recent": recent,
        "failed": failed,
        "failed_jobs": failed_jobs,
        "channels_err": channels_err,
        "servers": servers,
        "channel_count": db.execute(select(func.count()).select_from(Channel)).scalar() or 0,
    }


@router.get("/")
def dashboard(request: Request, db: Session = Depends(get_db)):
    app = load_settings(db)
    disk = library.disk_usage(rt.media_dir)
    stats = _stats(db)
    return render(
        request,
        "dashboard.html",
        **stats,
        plays=play_links(db, app, stats["recent"]),
        disk=disk,
        incoming=rt.incoming_dir,
        incoming_disk=library.disk_usage(rt.incoming_dir),
        app=app,
        ytdlp_version=YoutubeService.version(),
        next_check=rt.scheduler.next_check() if rt.scheduler else None,
        started_at=rt.started_at,
        cookies=rt.cookies_path.exists(),
        build=rt.build,
        update=rt.update,
        update_check=rt.settings.update_check,
        bgutil=rt.settings.bgutil_url,
    )


@router.get("/partials/activity")
def activity_partial(request: Request, db: Session = Depends(get_db)):
    return render(request, "partials/activity.html", **_stats(db))
