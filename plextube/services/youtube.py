"""yt-dlp wrapper: resolve a source, list its entries, fetch video info, download."""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

import yt_dlp
from yt_dlp.utils import DownloadError, ExtractorError

from ..settings_store import AppSettings

log = logging.getLogger("plextube.youtube")

_LIST_RE = re.compile(r"[?&]list=([A-Za-z0-9_-]+)")
_WATCH_RE = re.compile(r"(?:v=|youtu\.be/|/shorts/|/live/)([A-Za-z0-9_-]{11})")


class YtLogger:
    """Route yt-dlp messages to the standard logger."""

    def __init__(self, logger: logging.Logger | logging.LoggerAdapter):
        self._log = logger

    def debug(self, msg: str) -> None:
        if msg.startswith("[debug] "):
            self._log.debug(msg)
        else:
            self._log.info(msg)

    def info(self, msg: str) -> None:
        self._log.info(msg)

    def warning(self, msg: str) -> None:
        self._log.warning(msg)

    def error(self, msg: str) -> None:
        self._log.error(msg)


class YoutubeError(Exception):
    pass


class VideoUnavailable(YoutubeError):
    """Private, removed, members-only, upcoming... not an error of ours."""


@dataclass
class SourceInfo:
    kind: str  # channel | playlist
    youtube_id: str
    name: str
    handle: str | None
    description: str | None
    avatar_url: str | None
    url: str
    entry_count: int | None = None


@dataclass
class FlatEntry:
    id: str
    title: str
    url: str
    duration: int | None
    live_status: str | None
    thumbnail: str | None = None


@dataclass
class VideoInfo:
    id: str
    title: str
    description: str | None
    upload_date: date | None
    duration: int | None
    width: int | None
    height: int | None
    live_status: str | None
    webpage_url: str
    thumbnail: str | None
    channel_id: str | None
    raw: dict = field(default_factory=dict, repr=False)


@dataclass
class DownloadOptions:
    max_height: int | None = 1080
    prefer_h264: bool = True
    subtitles_langs: list[str] = field(default_factory=lambda: ["fr", "en"])
    auto_subs: bool = False
    sponsorblock_categories: list[str] = field(default_factory=list)


@dataclass
class DownloadResult:
    video_path: Path
    thumbnail_path: Path | None
    subtitle_paths: list[Path]
    info: dict

    @property
    def video_info(self) -> VideoInfo:
        return _to_video_info(self.info)


def build_format(max_height: int | None, prefer_h264: bool) -> str:
    h = f"[height<={max_height}]" if max_height else ""
    if prefer_h264:
        return f"bv*[vcodec^=avc1]{h}+ba[ext=m4a]/bv*{h}+ba/b{h}/b"
    return f"bv*{h}+ba/b{h}/b"


class YoutubeService:
    def __init__(self, settings: AppSettings, cookies_path: Path | None, bgutil_url: str | None):
        self.settings = settings
        self.cookies_path = (
            cookies_path if (settings.cookies_enabled and cookies_path and cookies_path.exists()) else None
        )
        self.bgutil_url = bgutil_url

    # ----- options -------------------------------------------------------------------------------
    def base_opts(self, logger: logging.Logger | logging.LoggerAdapter | None = None) -> dict:
        opts: dict = {
            "quiet": True,
            "no_warnings": False,
            "noprogress": True,
            "logger": YtLogger(logger or log),
            "ignoreerrors": False,
            "noplaylist": True,
            "sleep_interval_requests": self.settings.sleep_requests,
            "retries": 10,
            "fragment_retries": 10,
            "file_access_retries": 5,
            "extractor_args": {},
        }
        if self.settings.source_address:
            opts["source_address"] = self.settings.source_address
        if self.cookies_path:
            opts["cookiefile"] = str(self.cookies_path)
        if self.bgutil_url:
            opts["extractor_args"]["youtubepot-bgutilhttp"] = {"base_url": [self.bgutil_url]}
        if self.settings.player_client_list:
            opts["extractor_args"]["youtube"] = {"player_client": self.settings.player_client_list}
        return opts

    @staticmethod
    def version() -> str:
        return yt_dlp.version.__version__

    # ----- resolve -------------------------------------------------------------------------------
    def resolve_source(self, url: str) -> SourceInfo:
        url = url.strip()
        if not url.startswith("http"):
            url = "https://www.youtube.com/" + url.lstrip("/") if url.startswith("@") else "https://" + url
        m = _LIST_RE.search(url)
        if m:
            url = f"https://www.youtube.com/playlist?list={m.group(1)}"
        opts = self.base_opts()
        opts.update({"extract_flat": "in_playlist", "playlistend": 1, "skip_download": True})
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=False, process=False)
        except (DownloadError, ExtractorError) as exc:
            raise YoutubeError(str(exc)) from exc
        if not info:
            raise YoutubeError("nothing found at this URL")
        if info.get("_type") != "playlist":
            # A single video URL: use its channel instead.
            channel_id = info.get("channel_id")
            if not channel_id:
                raise YoutubeError("this URL is a single video without channel information")
            return self.resolve_source(f"https://www.youtube.com/channel/{channel_id}")
        thumbnails = info.get("thumbnails") or []
        avatar = None
        for t in thumbnails:
            if t.get("id") == "avatar_uncropped":
                avatar = t.get("url")
        if avatar is None and thumbnails and m:
            avatar = thumbnails[-1].get("url")
        if m:
            return SourceInfo(
                kind="playlist",
                youtube_id=info["id"],
                name=info.get("title") or info["id"],
                handle=info.get("uploader_id"),
                description=info.get("description"),
                avatar_url=avatar,
                url=url,
                entry_count=info.get("playlist_count"),
            )
        channel_id = info.get("channel_id") or info.get("id")
        if not channel_id or not channel_id.startswith("UC"):
            raise YoutubeError(f"could not determine the channel id of {url}")
        name = info.get("channel") or info.get("uploader") or info.get("title") or channel_id
        name = re.sub(r" - (Videos|Shorts|Live|Playlists|Podcasts|Home)$", "", name)
        return SourceInfo(
            kind="channel",
            youtube_id=channel_id,
            name=name,
            handle=info.get("uploader_id"),
            description=info.get("description"),
            avatar_url=avatar,
            url=f"https://www.youtube.com/channel/{channel_id}",
            entry_count=info.get("playlist_count"),
        )

    # ----- listing -------------------------------------------------------------------------------
    def iter_entries(self, tab_url: str, limit: int | None = None) -> Iterator[FlatEntry]:
        """Yield flat entries of a channel tab or playlist, newest first, lazily (pages fetched as needed)."""
        opts = self.base_opts()
        opts.update({"extract_flat": True, "skip_download": True, "lazy_playlist": True})
        if limit:
            opts["playlistend"] = limit
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(tab_url, download=False, process=False)
                if not info:
                    return
                entries = info.get("entries") or []
                count = 0
                for entry in entries:
                    if not entry or not entry.get("id"):
                        continue
                    thumbs = [t["url"] for t in entry.get("thumbnails") or [] if t.get("url")]
                    yield FlatEntry(
                        id=entry["id"],
                        title=entry.get("title") or "",
                        url=entry.get("url") or f"https://www.youtube.com/watch?v={entry['id']}",
                        duration=int(entry["duration"]) if entry.get("duration") else None,
                        live_status=entry.get("live_status"),
                        thumbnail=thumbs[-1] if thumbs else None,
                    )
                    count += 1
                    if limit and count >= limit:
                        return
        except (DownloadError, ExtractorError) as exc:
            msg = str(exc)
            if "does not have a" in msg and "tab" in msg:  # channel without this tab
                return
            raise YoutubeError(msg) from exc

    # ----- metadata ------------------------------------------------------------------------------
    def fetch_info(self, video_id: str) -> VideoInfo:
        opts = self.base_opts()
        opts.update({"skip_download": True})
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                raw = ydl.extract_info(f"https://www.youtube.com/watch?v={video_id}", download=False)
        except (DownloadError, ExtractorError) as exc:
            raise _classify(exc) from exc
        if not raw:
            raise VideoUnavailable(f"{video_id}: no information returned")
        return _to_video_info(raw)

    # ----- download ------------------------------------------------------------------------------
    def download(
        self,
        video_id: str,
        dest_dir: Path,
        options: DownloadOptions,
        progress: Callable[[dict], None] | None = None,
        logger: logging.Logger | logging.LoggerAdapter | None = None,
    ) -> DownloadResult:
        dest_dir.mkdir(parents=True, exist_ok=True)
        opts = self.base_opts(logger)
        postprocessors: list[dict] = [
            {"key": "FFmpegThumbnailsConvertor", "format": "jpg", "when": "before_dl"},
            {"key": "FFmpegVideoRemuxer", "preferedformat": "mp4"},
        ]
        if options.subtitles_langs:
            postprocessors.insert(
                1, {"key": "FFmpegSubtitlesConvertor", "format": "srt", "when": "before_dl"}
            )
        if options.sponsorblock_categories:
            postprocessors += [
                {
                    "key": "SponsorBlock",
                    "categories": options.sponsorblock_categories,
                    "api": "https://sponsor.ajay.app",
                    "when": "after_filter",
                },
                {"key": "ModifyChapters"},
            ]
        postprocessors += [
            {
                "key": "FFmpegMetadata",
                "add_chapters": True,
                "add_metadata": True,
                "add_infojson": "if_exists",
            },
            {"key": "EmbedThumbnail", "already_have_thumbnail": True},
        ]
        opts.update(
            {
                "format": build_format(options.max_height, options.prefer_h264),
                "merge_output_format": "mp4",
                "outtmpl": {"default": str(dest_dir / "%(id)s.%(ext)s")},
                "writethumbnail": True,
                "writesubtitles": bool(options.subtitles_langs),
                "writeautomaticsub": bool(options.subtitles_langs) and options.auto_subs,
                "subtitleslangs": options.subtitles_langs,
                "postprocessors": postprocessors,
                "sleep_interval": self.settings.sleep_interval,
                "max_sleep_interval": max(self.settings.max_sleep_interval, self.settings.sleep_interval),
                "sleep_interval_subtitles": self.settings.sleep_subtitles,
                "overwrites": True,
                "continuedl": True,
                "concurrent_fragment_downloads": 2,
                "progress_hooks": [progress] if progress else [],
            }
        )
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(f"https://www.youtube.com/watch?v={video_id}", download=True)
        except (DownloadError, ExtractorError) as exc:
            raise _classify(exc) from exc
        if not info:
            raise YoutubeError(f"{video_id}: download returned nothing")
        video_path = _final_path(info, dest_dir, video_id)
        if video_path is None or not video_path.exists():
            raise YoutubeError(f"{video_id}: downloaded file not found in {dest_dir}")
        thumb = next(
            (p for p in (dest_dir / f"{video_id}.jpg", dest_dir / f"{video_id}.webp") if p.exists()), None
        )
        subs = sorted(p for p in dest_dir.glob(f"{video_id}.*.srt"))
        return DownloadResult(video_path=video_path, thumbnail_path=thumb, subtitle_paths=subs, info=info)


def _final_path(info: dict, dest_dir: Path, video_id: str) -> Path | None:
    for d in info.get("requested_downloads") or []:
        fp = d.get("filepath")
        if fp:
            return Path(fp)
    fp = info.get("filepath")
    if fp:
        return Path(fp)
    for ext in ("mp4", "mkv", "webm"):
        p = dest_dir / f"{video_id}.{ext}"
        if p.exists():
            return p
    return None


def _to_video_info(raw: dict) -> VideoInfo:
    upload = None
    if raw.get("upload_date"):
        try:
            upload = datetime.strptime(raw["upload_date"], "%Y%m%d").date()
        except ValueError:
            upload = None
    elif raw.get("timestamp"):
        upload = datetime.fromtimestamp(raw["timestamp"]).date()
    return VideoInfo(
        id=raw["id"],
        title=raw.get("title") or raw["id"],
        description=raw.get("description"),
        upload_date=upload,
        duration=int(raw["duration"]) if raw.get("duration") else None,
        width=raw.get("width"),
        height=raw.get("height"),
        live_status=raw.get("live_status"),
        webpage_url=raw.get("webpage_url") or f"https://www.youtube.com/watch?v={raw['id']}",
        thumbnail=raw.get("thumbnail"),
        channel_id=raw.get("channel_id"),
        raw=raw,
    )


_UNAVAILABLE_MARKERS = (
    "Private video",
    "Video unavailable",
    "This video is unavailable",
    "members-only",
    "Join this channel",
    "has been removed",
    "This live event will begin",
    "Premieres in",
    "This video is private",
    "This video has been removed",
    "not available in your country",
    "age-restricted",
    "Sign in to confirm your age",
)


def _classify(exc: Exception) -> YoutubeError:
    msg = str(exc)
    if any(marker.lower() in msg.lower() for marker in _UNAVAILABLE_MARKERS):
        return VideoUnavailable(msg)
    return YoutubeError(msg)


def extract_video_id(url: str) -> str | None:
    m = _WATCH_RE.search(url)
    return m.group(1) if m else None
