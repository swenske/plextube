"""Prometheus metrics."""

from __future__ import annotations

from prometheus_client import CollectorRegistry, Counter, Gauge, Info, generate_latest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

registry = CollectorRegistry()

DOWNLOADS = Counter(
    "plextube_downloads_total", "Downloads by result", ["channel", "status"], registry=registry
)
DOWNLOAD_BYTES = Counter("plextube_download_bytes_total", "Bytes downloaded", ["channel"], registry=registry)
CHECKS = Counter("plextube_checks_total", "Channel checks", ["channel", "status"], registry=registry)
PLEX_SYNC = Counter("plextube_plex_sync_total", "Plex sync runs", ["server", "status"], registry=registry)
NOTIFICATIONS = Counter("plextube_notifications_total", "ntfy notifications", ["status"], registry=registry)
LAST_CHECK = Gauge(
    "plextube_channel_last_check_timestamp", "Last check (unix time)", ["channel"], registry=registry
)
JOBS = Gauge("plextube_jobs", "Jobs by status", ["status"], registry=registry)
VIDEOS = Gauge("plextube_videos", "Videos by status", ["status"], registry=registry)
CHANNELS = Gauge("plextube_channels", "Channels by state", ["state"], registry=registry)
MEDIA_BYTES = Gauge("plextube_media_bytes", "Size of downloaded videos on disk", registry=registry)
DOWNLOAD_PROGRESS = Gauge(
    "plextube_download_progress_ratio", "Progress of active downloads", ["video_id"], registry=registry
)
INFO = Info("plextube", "plextube build information", registry=registry)


def refresh_gauges(session: Session) -> None:
    from ..db.models import Channel, Job, Video

    for status in ("queued", "running", "done", "failed", "cancelled"):
        JOBS.labels(status=status).set(0)
    for status, count in session.execute(select(Job.status, func.count()).group_by(Job.status)):
        JOBS.labels(status=status).set(count)
    for status in ("new", "queued", "downloading", "done", "failed", "ignored", "skipped", "deleted"):
        VIDEOS.labels(status=status).set(0)
    for status, count in session.execute(select(Video.status, func.count()).group_by(Video.status)):
        VIDEOS.labels(status=status).set(count)
    enabled = session.execute(
        select(func.count()).select_from(Channel).where(Channel.enabled.is_(True))
    ).scalar()
    total = session.execute(select(func.count()).select_from(Channel)).scalar()
    CHANNELS.labels(state="enabled").set(enabled or 0)
    CHANNELS.labels(state="disabled").set((total or 0) - (enabled or 0))
    size = session.execute(select(func.sum(Video.size)).where(Video.status == "done")).scalar()
    MEDIA_BYTES.set(size or 0)


def render() -> bytes:
    return generate_latest(registry)
