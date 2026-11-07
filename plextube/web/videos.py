from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from ..db.base import get_db
from ..db.models import Video, VideoStatus
from ..runtime import rt
from ..services import library
from ..services.jobs import enqueue_download, enqueue_plex_sync
from ..settings_store import load_settings
from .common import hx_redirect, render
from .play import play_links

router = APIRouter(prefix="/videos")


def _back(video: Video) -> str:
    return f"/channels/{video.channel_id}"


@router.get("/{video_id}")
def detail(request: Request, video_id: int, db: Session = Depends(get_db)):
    v = db.get(Video, video_id)
    if v is None:
        return hx_redirect("/channels", "Video not found.", "error")
    files = library.sidecar_files(rt.media_dir, v)
    play = play_links(db, load_settings(db), [v]).get(v.id)
    return render(request, "video_detail.html", v=v, files=files, play=play)


@router.post("/{video_id}/download")
def download(video_id: int, db: Session = Depends(get_db)):
    v = db.get(Video, video_id)
    if v is None:
        return hx_redirect("/channels", "Video not found.", "error")
    if v.status in (
        VideoStatus.FAILED,
        VideoStatus.SKIPPED,
        VideoStatus.IGNORED,
        VideoStatus.NEW,
        VideoStatus.DELETED,
    ):
        v.status = VideoStatus.NEW
        v.attempts = 0
        v.error = None
        if v.season is None or v.episode is None:
            from datetime import date

            from ..services import naming

            v.season = (v.upload_date or date.today()).year
            v.episode = naming.next_episode_number(db, v.channel_id, v.season)
        enqueue_download(db, v, priority=3)
        db.commit()
        return hx_redirect(_back(v), f"Download queued: {v.title}")
    return hx_redirect(_back(v), f"Nothing to do, video is {v.status}.", "warning")


@router.post("/{video_id}/ignore")
def ignore(video_id: int, db: Session = Depends(get_db)):
    v = db.get(Video, video_id)
    if v is None:
        return hx_redirect("/channels", "Video not found.", "error")
    if v.status in (VideoStatus.NEW, VideoStatus.QUEUED, VideoStatus.FAILED, VideoStatus.SKIPPED):
        v.status = VideoStatus.IGNORED
        v.note = "ignored by user"
        db.commit()
    return hx_redirect(_back(v), "Video ignored.")


@router.post("/{video_id}/delete")
def delete(video_id: int, db: Session = Depends(get_db)):
    v = db.get(Video, video_id)
    if v is None:
        return hx_redirect("/channels", "Video not found.", "error")
    if v.status == VideoStatus.DONE:
        n = library.delete_video_files(rt.media_dir, v)
        v.status = VideoStatus.DELETED
        v.note = "deleted by user"
        enqueue_plex_sync(db, v.channel, empty_trash=True)
        db.commit()
        return hx_redirect(_back(v), f"Deleted {n} file(s); Plex sync queued.")
    return hx_redirect(_back(v), "Only downloaded videos can be deleted.", "warning")


@router.post("/{video_id}/resync")
def resync(video_id: int, db: Session = Depends(get_db)):
    v = db.get(Video, video_id)
    if v is None:
        return hx_redirect("/channels", "Video not found.", "error")
    for item in v.plex_items:
        item.synced_at = None
    enqueue_plex_sync(db, v.channel)
    db.commit()
    return hx_redirect(_back(v), "Plex sync queued.")
