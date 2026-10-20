"""File and folder naming for the Plex TV-show layout, episode numbering, Shorts detection."""

from __future__ import annotations

import re
import unicodedata
from pathlib import PurePosixPath

from sqlalchemy import func, select
from sqlalchemy.orm import Session

_INVALID = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_SPACES = re.compile(r"\s+")

SHORT_MAX_DURATION = 180  # YouTube Shorts are up to 3 minutes since October 2024


def sanitize(name: str | None, max_len: int = 120, fallback: str = "untitled") -> str:
    """Make a string safe as a file/folder name on ext4, CIFS and Plex's scanner."""
    text = unicodedata.normalize("NFC", name or "")
    text = _INVALID.sub(" ", text)
    text = text.replace("…", "...")
    text = _SPACES.sub(" ", text).strip(" .")
    if len(text) > max_len:
        text = text[:max_len].rstrip(" .")
    return text or fallback


def channel_folder(name: str) -> str:
    return sanitize(name, max_len=100, fallback="channel")


def episode_basename(channel_name: str, season: int, episode: int, title: str, video_id: str) -> str:
    return f"{sanitize(channel_name, 100)} - S{season}E{episode:03d} - {sanitize(title, 80)} [{video_id}]"


def season_folder(season: int) -> str:
    return f"Season {season}"


def episode_relpath(channel_name: str, season: int, basename: str, ext: str) -> str:
    """Path relative to the media root, POSIX style, as stored in Video.file_path."""
    return str(PurePosixPath(channel_folder(channel_name)) / season_folder(season) / f"{basename}.{ext}")


def next_episode_number(session: Session, channel_id: int, season: int) -> int:
    from ..db.models import Video

    current = session.execute(
        select(func.max(Video.episode)).where(Video.channel_id == channel_id, Video.season == season)
    ).scalar()
    return (current or 0) + 1


def is_short(info: dict) -> bool:
    """Heuristic on a full yt-dlp info dict: Shorts URL, or short vertical video."""
    url = info.get("webpage_url") or info.get("original_url") or ""
    if "/shorts/" in url:
        return True
    duration = info.get("duration") or 0
    width, height = info.get("width") or 0, info.get("height") or 0
    if duration and duration <= SHORT_MAX_DURATION and width and height and height > width:
        return True
    return False
