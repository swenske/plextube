"""Files on the media volume: channel folders, posters, deletions."""

from __future__ import annotations

import errno
import logging
import re
import shutil
from pathlib import Path

import httpx

from ..db.models import Channel, Video
from . import naming

log = logging.getLogger("plextube.library")


def channel_dir(media_dir: Path, channel: Channel) -> Path:
    return media_dir / naming.channel_folder(channel.name)


class NotEnoughSpace(Exception):
    pass


def incoming_dir(root: Path, video_id: str) -> Path:
    """The download folder of one video, under the incoming root (runtime.incoming_dir)."""
    return root / video_id


_VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")


def clean_incoming_root(root: Path) -> int:
    """Remove the download folders a crash or a restart left behind (nothing runs at start-up).

    Only folders named like a YouTube id: PLEXTUBE_INCOMING_DIR may point at a shared folder."""
    count = 0
    for p in root.iterdir():
        if p.is_dir() and _VIDEO_ID.fullmatch(p.name):
            shutil.rmtree(p, ignore_errors=True)
            count += 1
    return count


# Upper estimates of YouTube's video + audio bitrates by maximum height, in bytes per second.
_RATES = ((480, 250_000), (720, 500_000), (1080, 1_000_000), (1440, 2_000_000))
_RATE_ABOVE = 4_000_000


def space_needed(duration: int | None, max_height: int | None) -> int:
    """Room to download and post-process a video: the separate streams, the merged file and a
    rewritten copy, about 3x the video. An unknown duration counts as one hour."""
    rate = next((r for h, r in _RATES if max_height and max_height <= h), _RATE_ABOVE)
    return 3 * (duration or 3600) * rate


def check_space(folder: Path, needed: int) -> None:
    usage = disk_usage(folder)
    if usage is not None and usage[1] < needed:
        raise NotEnoughSpace(
            f"not enough space in {folder}: {usage[1] / 1e9:.1f} GB free, "
            f"about {needed / 1e9:.1f} GB needed to download and post-process this video"
        )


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
    """Put a finished file in place; whoever watches the library never sees it partial.

    On the same filesystem, a rename. Across filesystems (a local incoming folder, the library on a
    network share), a copy under a hidden temporary name next to the destination, then a rename."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    try:
        src.replace(dst)
        return
    except OSError as exc:
        if exc.errno != errno.EXDEV:
            raise
    tmp = dst.with_name(f".{dst.name}.part")
    try:
        # contents only: a CIFS/NFS mount often refuses the chmod/utime of copy2()
        shutil.copyfile(src, tmp)
        tmp.replace(dst)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    src.unlink()


def cleanup_incoming(path: Path) -> None:
    shutil.rmtree(path, ignore_errors=True)


def disk_usage(path: Path) -> tuple[int, int] | None:
    try:
        usage = shutil.disk_usage(path)
    except OSError:
        return None
    return usage.total, usage.free
