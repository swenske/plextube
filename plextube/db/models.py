"""Database model."""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .base import Base


class VideoStatus:
    NEW = "new"  # known, waiting for a download job
    QUEUED = "queued"
    DOWNLOADING = "downloading"
    DONE = "done"
    FAILED = "failed"
    IGNORED = "ignored"  # user decision or short
    SKIPPED = "skipped"  # older than the channel backfill, downloadable on request
    DELETED = "deleted"  # removed by retention or the user, kept so it is not downloaded again

    ALL = (NEW, QUEUED, DOWNLOADING, DONE, FAILED, IGNORED, SKIPPED, DELETED)


class JobStatus:
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    CANCELLED = "cancelled"


class BackfillMode:
    LAST_N = "last_n"
    SINCE = "since"
    ALL = "all"


class User(Base):
    __tablename__ = "user"
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class Setting(Base):
    __tablename__ = "setting"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text)  # JSON encoded


class Channel(Base):
    __tablename__ = "channel"
    id: Mapped[int] = mapped_column(primary_key=True)
    url: Mapped[str] = mapped_column(String(512))
    kind: Mapped[str] = mapped_column(String(16), default="channel")  # channel | playlist
    youtube_id: Mapped[str] = mapped_column(String(64), unique=True)
    handle: Mapped[str | None] = mapped_column(String(128))
    name: Mapped[str] = mapped_column(String(128), unique=True)  # folder / Plex show title
    description: Mapped[str | None] = mapped_column(Text)
    avatar_url: Mapped[str | None] = mapped_column(String(1024))
    poster_synced: Mapped[bool] = mapped_column(Boolean, default=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    include_streams: Mapped[bool] = mapped_column(Boolean, default=False)
    include_shorts: Mapped[bool] = mapped_column(Boolean, default=False)
    max_height: Mapped[int | None] = mapped_column(Integer)  # None -> global default
    prefer_h264: Mapped[bool | None] = mapped_column(Boolean)
    subtitles_langs: Mapped[str | None] = mapped_column(String(64))
    sponsorblock: Mapped[bool | None] = mapped_column(Boolean)
    backfill_mode: Mapped[str] = mapped_column(String(16), default=BackfillMode.LAST_N)
    backfill_value: Mapped[str | None] = mapped_column(String(32))  # "5" or "2026-01-01"
    since_date: Mapped[date | None] = mapped_column(Date)  # watermark: older uploads are skipped
    keep_last_n: Mapped[int | None] = mapped_column(Integer)
    delete_after_watched_days: Mapped[int | None] = mapped_column(Integer)
    # Regular expressions on the title, one per line (services/filters.py): when `title_include` has
    # any, a video must match one of them; it must match none of `title_exclude`.
    title_include: Mapped[str | None] = mapped_column(Text)
    title_exclude: Mapped[str | None] = mapped_column(Text)
    last_checked: Mapped[datetime | None] = mapped_column(DateTime)
    last_error: Mapped[str | None] = mapped_column(Text)
    error_count: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    videos: Mapped[list[Video]] = relationship(back_populates="channel", cascade="all, delete-orphan")

    @property
    def tab_urls(self) -> list[tuple[str, str]]:
        """(tab name, url) pairs to list."""
        if self.kind == "playlist":
            return [("playlist", f"https://www.youtube.com/playlist?list={self.youtube_id}")]
        base = f"https://www.youtube.com/channel/{self.youtube_id}"
        tabs = [("videos", f"{base}/videos")]
        if self.include_streams:
            tabs.append(("streams", f"{base}/streams"))
        if self.include_shorts:
            tabs.append(("shorts", f"{base}/shorts"))
        return tabs

    @property
    def youtube_url(self) -> str:
        if self.kind == "playlist":
            return f"https://www.youtube.com/playlist?list={self.youtube_id}"
        return f"https://www.youtube.com/channel/{self.youtube_id}"


class Video(Base):
    __tablename__ = "video"
    id: Mapped[int] = mapped_column(primary_key=True)
    video_id: Mapped[str] = mapped_column(String(32), unique=True)
    channel_id: Mapped[int] = mapped_column(ForeignKey("channel.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(512))
    description: Mapped[str | None] = mapped_column(Text)
    upload_date: Mapped[date | None] = mapped_column(Date)
    duration: Mapped[int | None] = mapped_column(Integer)
    is_short: Mapped[bool] = mapped_column(Boolean, default=False)
    is_live: Mapped[bool] = mapped_column(Boolean, default=False)
    thumbnail_url: Mapped[str | None] = mapped_column(String(1024))
    season: Mapped[int | None] = mapped_column(Integer)
    episode: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16), default=VideoStatus.NEW, index=True)
    file_path: Mapped[str | None] = mapped_column(String(1024))  # relative to the media root
    size: Mapped[int | None] = mapped_column(Integer)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime)
    error: Mapped[str | None] = mapped_column(Text)
    note: Mapped[str | None] = mapped_column(String(255))
    downloaded_at: Mapped[datetime | None] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    channel: Mapped[Channel] = relationship(back_populates="videos")
    plex_items: Mapped[list[PlexItem]] = relationship(back_populates="video", cascade="all, delete-orphan")

    @property
    def code(self) -> str:
        if self.season is None or self.episode is None:
            return ""
        return f"S{self.season}E{self.episode:03d}"

    @property
    def watch_url(self) -> str:
        return f"https://www.youtube.com/watch?v={self.video_id}"


class PlexServer(Base):
    __tablename__ = "plex_server"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(64), unique=True)
    url: Mapped[str] = mapped_column(String(255))
    token_enc: Mapped[str] = mapped_column(Text)
    section_title: Mapped[str] = mapped_column(String(64), default="YouTube")
    section_id: Mapped[int | None] = mapped_column(Integer)
    path_prefix: Mapped[str] = mapped_column(String(512))
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    last_ok: Mapped[datetime | None] = mapped_column(DateTime)
    last_error: Mapped[str | None] = mapped_column(Text)
    machine_identifier: Mapped[str | None] = mapped_column(String(64))
    version: Mapped[str | None] = mapped_column(String(64))

    items: Mapped[list[PlexItem]] = relationship(back_populates="server", cascade="all, delete-orphan")


class PlexItem(Base):
    __tablename__ = "plex_item"
    __table_args__ = (UniqueConstraint("video_id", "server_id", name="uq_plex_item"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    video_id: Mapped[int] = mapped_column(ForeignKey("video.id", ondelete="CASCADE"), index=True)
    server_id: Mapped[int] = mapped_column(ForeignKey("plex_server.id", ondelete="CASCADE"), index=True)
    rating_key: Mapped[str] = mapped_column(String(32))
    show_rating_key: Mapped[str | None] = mapped_column(String(32))
    synced_at: Mapped[datetime | None] = mapped_column(DateTime)
    view_count: Mapped[int] = mapped_column(Integer, default=0)
    last_viewed_at: Mapped[datetime | None] = mapped_column(DateTime)

    video: Mapped[Video] = relationship(back_populates="plex_items")
    server: Mapped[PlexServer] = relationship(back_populates="items")


class Job(Base):
    __tablename__ = "job"
    id: Mapped[int] = mapped_column(primary_key=True)
    type: Mapped[str] = mapped_column(String(32), index=True)
    payload: Mapped[str] = mapped_column(Text, default="{}")  # JSON
    dedupe_key: Mapped[str | None] = mapped_column(String(128), index=True)
    status: Mapped[str] = mapped_column(String(16), default=JobStatus.QUEUED, index=True)
    priority: Mapped[int] = mapped_column(Integer, default=5)
    run_after: Mapped[datetime | None] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime)
    log: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)
    duration: Mapped[float | None] = mapped_column(Float)

    @property
    def label(self) -> str:
        import json

        try:
            p = json.loads(self.payload or "{}")
        except ValueError:
            p = {}
        return p.get("label") or ""
