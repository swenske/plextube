"""Files on the media volume: channel folders, posters, deletions."""

from __future__ import annotations

import logging
import shutil
from pathlib import Path

import httpx

from ..db.models import Channel, Video
from . import naming

log = logging.getLogger("plextube.library")


def channel_dir(media_dir: Path, channel: Channel) -> Path:
    return media_dir / naming.channel_folder(channel.name)


def incoming_dir(media_dir: Path, video_id: str) -> Path:
    return media_dir / ".incoming" / video_id


def ensure_poster(media_dir: Path, channel: Channel, force: bool = False) -> bool:
    """Download the channel avatar as poster.jpg (read by Plex's Local Media Assets).

    Returns True if the file was written."""
    if not channel.avatar_url:
        return False
    target = channel_dir(media_dir, channel) / "poster.jpg"
    if target.exists() and not force:
        return False
    try:
        resp = httpx.get(channel.avatar_url, timeout=20, follow_redirects=True)
        resp.raise_for_status()
    except httpx.HTTPError as exc:
        log.warning("poster download failed for %s: %s", channel.name, exc)
        return False
    target.parent.mkdir(parents=True, exist_ok=True)
    data = resp.content
    if resp.headers.get("content-type", "").startswith("image/webp") or data[:4] == b"RIFF":
        data = _webp_to_jpeg(data)
        if data is None:
            return False
    tmp = target.with_suffix(".jpg.tmp")
    tmp.write_bytes(data)
    tmp.replace(target)
    return True


def _webp_to_jpeg(data: bytes) -> bytes | None:
    import subprocess
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "in.webp"
        dst = Path(tmp) / "out.jpg"
        src.write_bytes(data)
        try:
            subprocess.run(
                ["ffmpeg", "-y", "-loglevel", "error", "-i", str(src), str(dst)], check=True, timeout=60
            )
        except (subprocess.SubprocessError, FileNotFoundError) as exc:
            log.warning("webp -> jpeg conversion failed: %s", exc)
            return None
        return dst.read_bytes()


def sidecar_files(media_dir: Path, video: Video) -> list[Path]:
    """The video file and everything next to it sharing its basename (thumbnail, subtitles)."""
    if not video.file_path:
        return []
    path = media_dir / video.file_path
    prefix = path.name.rsplit(".", 1)[0] + "."
    if not path.parent.exists():
        return []
    return sorted(p for p in path.parent.iterdir() if p.name.startswith(prefix))


def delete_video_files(media_dir: Path, video: Video) -> int:
    count = 0
    for p in sidecar_files(media_dir, video):
        try:
            p.unlink()
            count += 1
        except OSError as exc:
            log.warning("cannot delete %s: %s", p, exc)
    return count


def move_into_library(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    try:
        src.replace(dst)
    except OSError:
        shutil.move(str(src), str(dst))


def cleanup_incoming(path: Path) -> None:
    shutil.rmtree(path, ignore_errors=True)


def disk_usage(path: Path) -> tuple[int, int] | None:
    try:
        usage = shutil.disk_usage(path)
    except OSError:
        return None
    return usage.total, usage.free
