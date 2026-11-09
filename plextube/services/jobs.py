"""Job types, enqueue helpers and job handlers (run in worker threads)."""

from __future__ import annotations

import json
import logging
import time
from datetime import date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db.base import session_scope
from ..db.models import BackfillMode, Channel, Job, JobStatus, PlexItem, PlexServer, Video, VideoStatus
from ..runtime import rt
from ..settings_store import AppSettings, load_settings
from . import filters, library, metrics, naming
from .notify import ntfy
from .plex import EPISODE, SHOW, PlexClient, PlexError
from .youtube import DownloadOptions, FlatEntry, VideoInfo, VideoUnavailable, YoutubeError

log = logging.getLogger("plextube.jobs")

JOB_CHECK = "check_channel"
JOB_DOWNLOAD = "download"
JOB_PLEX_SYNC = "plex_sync"
JOB_RETENTION = "retention"
JOB_POSTERS = "posters"
JOB_PLEX_CLEANUP = "plex_cleanup"

DOWNLOAD_TYPES = {JOB_DOWNLOAD}


class JobContext:
    def __init__(self, job_id: int, job_type: str):
        self.job_id = job_id
        self.job_type = job_type
        self.lines: list[str] = []
        self.logger = logging.LoggerAdapter(log, {"job_id": job_id, "job_type": job_type})

    def log(self, msg: str, level: int = logging.INFO) -> None:
        self.lines.append(f"{datetime.now():%H:%M:%S} {msg}")
        self.logger.log(level, msg)

    @property
    def text(self) -> str:
        return "\n".join(self.lines[-300:])


# ----- enqueue -----------------------------------------------------------------------------------


def enqueue(
    session: Session,
    job_type: str,
    payload: dict,
    priority: int = 5,
    dedupe_key: str | None = None,
    delay: int | None = None,
    label: str | None = None,
) -> Job | None:
    if dedupe_key:
        existing = session.execute(
            select(Job).where(Job.dedupe_key == dedupe_key, Job.status == JobStatus.QUEUED)
        ).scalar_one_or_none()
        if existing:
            if delay:  # push the debounce window
                existing.run_after = datetime.now() + timedelta(seconds=delay)
            return None
    if label:
        payload = {**payload, "label": label}
    job = Job(
        type=job_type,
        payload=json.dumps(payload),
        priority=priority,
        dedupe_key=dedupe_key,
        run_after=datetime.now() + timedelta(seconds=delay) if delay else None,
    )
    session.add(job)
    session.flush()
    return job


def enqueue_check(
    session: Session, channel: Channel, backfill: bool = False, priority: int = 5
) -> Job | None:
    return enqueue(
        session,
        JOB_CHECK,
        {"channel_id": channel.id, "backfill": backfill},
        priority=priority,
        dedupe_key=f"check:{channel.id}",
        label=channel.name,
    )


def enqueue_download(session: Session, video: Video, priority: int = 5) -> Job | None:
    if video.status not in (VideoStatus.NEW, VideoStatus.FAILED, VideoStatus.SKIPPED, VideoStatus.QUEUED):
        return None
    job = enqueue(
        session,
        JOB_DOWNLOAD,
        {"video_id": video.id},
        priority=priority,
        dedupe_key=f"download:{video.id}",
        label=f"{video.channel.name}: {video.title}" if video.channel else video.title,
    )
    if job:
        video.status = VideoStatus.QUEUED
    return job


def enqueue_plex_sync(
    session: Session, channel: Channel, empty_trash: bool = False, delay: int | None = None
):
    return enqueue(
        session,
        JOB_PLEX_SYNC,
        {"channel_id": channel.id, "empty_trash": empty_trash},
        priority=4,
        dedupe_key=f"plex_sync:{channel.id}",
        delay=delay,
        label=channel.name,
    )


def enqueue_retention(session: Session) -> Job | None:
    return enqueue(session, JOB_RETENTION, {}, priority=6, dedupe_key="retention", label="retention")


def enqueue_plex_cleanup(session: Session) -> Job | None:
    """After files were deleted outside a channel sync: rescan and empty the trash on every server."""
    return enqueue(
        session, JOB_PLEX_CLEANUP, {}, priority=4, dedupe_key="plex_cleanup", delay=20, label="plex cleanup"
    )


def enqueue_posters(session: Session) -> Job | None:
    return enqueue(session, JOB_POSTERS, {}, priority=6, dedupe_key="posters", label="posters")


# ----- helpers -----------------------------------------------------------------------------------


def download_options(app: AppSettings, channel: Channel) -> DownloadOptions:
    langs = channel.subtitles_langs if channel.subtitles_langs is not None else app.subtitles_langs
    sb = channel.sponsorblock if channel.sponsorblock is not None else app.sponsorblock_enabled
    return DownloadOptions(
        max_height=channel.max_height if channel.max_height is not None else app.default_max_height,
        prefer_h264=channel.prefer_h264 if channel.prefer_h264 is not None else app.default_prefer_h264,
        subtitles_langs=[x.strip() for x in (langs or "").split(",") if x.strip()],
        auto_subs=app.auto_subs,
        sponsorblock_categories=app.sponsorblock_category_list if sb else [],
    )


def _parse_backfill(channel: Channel, app: AppSettings) -> tuple[str, int, date | None]:
    mode = channel.backfill_mode or BackfillMode.LAST_N
    n = app.default_backfill_n
    since = None
    if mode == BackfillMode.LAST_N:
        try:
            n = int(channel.backfill_value or n)
        except ValueError:
            pass
    elif mode == BackfillMode.SINCE:
        try:
            since = date.fromisoformat(channel.backfill_value or "")
        except ValueError:
            since = None
            mode = BackfillMode.ALL
    return mode, n, since


# ----- handlers ----------------------------------------------------------------------------------


def check_channel(ctx: JobContext, payload: dict) -> None:
    channel_id = int(payload["channel_id"])
    backfill = bool(payload.get("backfill"))
    with session_scope() as s:
        channel = s.get(Channel, channel_id)
        if channel is None:
            ctx.log("channel no longer exists")
            return
        app = load_settings(s)
        retry_before = datetime.now() - timedelta(hours=app.retry_failed_after_hours)
        known = {
            v.video_id: (
                v.status,
                # failed videos are retried max_attempts times, then once per retry window
                0 if (v.last_attempt_at and v.last_attempt_at < retry_before) else v.attempts,
                v.id,
            )
            for v in channel.videos
        }
        tabs = channel.tab_urls
        name = channel.name
        include_shorts = channel.include_shorts
        since_date = channel.since_date
        title_filter = filters.TitleFilter.of(channel)
        mode, n, since = _parse_backfill(channel, app)
    ctx.logger.extra["channel"] = name
    yt = rt.youtube(app)
    accepted: list[tuple[VideoInfo, str]] = []
    other: list[tuple[VideoInfo, str, str]] = []
    requeue: list[int] = []
    fetched = 0
    try:
        for tab, url in tabs:
            if backfill and mode in (BackfillMode.ALL, BackfillMode.SINCE):
                limit = None
            elif backfill:
                limit = max(app.check_limit, n + 10)
            else:
                limit = app.check_limit
            ctx.log(f"listing {tab} ({'all' if limit is None else limit} entries max)")
            for entry in yt.iter_entries(url, limit):
                if entry.id in known:
                    status, attempts, vid = known[entry.id]
                    if status == VideoStatus.FAILED and attempts < app.max_attempts:
                        requeue.append(vid)
                    elif status == VideoStatus.NEW:
                        requeue.append(vid)
                    continue
                if backfill and mode == BackfillMode.LAST_N and len(accepted) >= n:
                    break
                if entry.live_status in ("is_upcoming", "is_live"):
                    continue
                # On the listing's title: a video the filters set aside costs no metadata request.
                note = title_filter.reason(entry.title) if title_filter and entry.title else None
                if note:
                    ctx.log(f"{entry.id}: {note}")
                    other.append((_flat_info(entry), VideoStatus.IGNORED, note))
                    known[entry.id] = (VideoStatus.IGNORED, 0, 0)
                    continue
                try:
                    info = yt.fetch_info(entry.id)
                    fetched += 1
                except VideoUnavailable as exc:
                    msg = str(exc)
                    if "live event" in msg.lower() or "premieres" in msg.lower():
                        ctx.log(f"{entry.id}: not yet available, will retry")
                        continue
                    ctx.log(f"{entry.id}: unavailable, ignored ({msg[:120]})")
                    other.append((_flat_info(entry), VideoStatus.IGNORED, msg[:200]))
                    known[entry.id] = (VideoStatus.IGNORED, 0, 0)
                    continue
                known[entry.id] = (VideoStatus.NEW, 0, 0)
                if info.live_status in ("is_upcoming", "is_live", "post_live"):
                    continue
                note = title_filter.reason(info.title) if title_filter and not entry.title else None
                if note:  # the listing had no title
                    other.append((info, VideoStatus.IGNORED, note))
                    continue
                short = tab == "shorts" or naming.is_short(info.raw)
                if short and not include_shorts:
                    other.append((info, VideoStatus.IGNORED, "short"))
                    continue
                if (
                    backfill
                    and mode == BackfillMode.SINCE
                    and since
                    and info.upload_date
                    and info.upload_date < since
                ):
                    ctx.log(f"{entry.id}: older than {since}, stopping this tab")
                    break
                if not backfill and since_date and info.upload_date and info.upload_date < since_date:
                    other.append((info, VideoStatus.SKIPPED, f"older than backfill ({since_date})"))
                    continue
                accepted.append((info, tab))
    except YoutubeError as exc:
        with session_scope() as s:
            channel = s.get(Channel, channel_id)
            if channel:
                channel.last_error = str(exc)[:1000]
                channel.error_count = (channel.error_count or 0) + 1
                channel.last_checked = datetime.now()
                count = channel.error_count
        metrics.CHECKS.labels(channel=name, status="error").inc()
        if app.ntfy_on_error and count in (3, 24):
            ntfy(app, f"plextube: {name} failing", str(exc)[:300], tags="warning", priority=4)
        raise

    accepted.sort(key=lambda it: (it[0].upload_date or date.today(), it[0].id))
    with session_scope() as s:
        channel = s.get(Channel, channel_id)
        if channel is None:
            return
        # Another check of this channel may have run meanwhile: skip what it already inserted.
        present = set(s.execute(select(Video.video_id).where(Video.channel_id == channel.id)).scalars())
        for info, status, note in other:
            if info.id not in present:
                s.add(_new_video(channel, info, status, note=note, tab="videos"))
        created = 0
        for info, tab in accepted:
            if info.id in present:
                continue
            season = (info.upload_date or date.today()).year
            episode = naming.next_episode_number(s, channel.id, season)
            video = _new_video(channel, info, VideoStatus.NEW, tab=tab, season=season, episode=episode)
            s.add(video)
            s.flush()
            enqueue_download(s, video, priority=7 if backfill else 5)
            created += 1
        for vid in requeue:
            video = s.get(Video, vid)
            if video is not None:
                video.status = VideoStatus.NEW
                enqueue_download(s, video, priority=6)
        if backfill:
            if mode == BackfillMode.LAST_N and accepted:
                dates = [i.upload_date for i, _ in accepted if i.upload_date]
                channel.since_date = min(dates) if dates else None
            elif mode == BackfillMode.SINCE:
                channel.since_date = since
            else:
                channel.since_date = None
        channel.last_checked = datetime.now()
        channel.last_error = None
        channel.error_count = 0
    metrics.CHECKS.labels(channel=name, status="ok").inc()
    metrics.LAST_CHECK.labels(channel=name).set(time.time())
    ctx.log(
        f"done: {created} new, {len(other)} ignored/skipped, {len(requeue)} re-queued, "
        f"{fetched} metadata fetches"
    )


def _flat_info(entry: FlatEntry) -> VideoInfo:
    """What the listing tells of a video whose metadata is not read."""
    return VideoInfo(
        id=entry.id,
        title=entry.title,
        description=None,
        upload_date=None,
        duration=entry.duration,
        width=None,
        height=None,
        live_status=entry.live_status,
        webpage_url=entry.url,
        thumbnail=entry.thumbnail,
        channel_id=None,
    )


def _new_video(
    channel: Channel,
    info: VideoInfo,
    status: str,
    note: str | None = None,
    tab: str = "videos",
    season: int | None = None,
    episode: int | None = None,
) -> Video:
    return Video(
        video_id=info.id,
        channel_id=channel.id,
        title=info.title[:512],
        description=info.description,
        upload_date=info.upload_date,
        duration=info.duration,
        is_short=tab == "shorts" or (bool(info.raw) and naming.is_short(info.raw)),
        is_live=tab == "streams" or info.live_status in ("was_live",),
        thumbnail_url=info.thumbnail,
        season=season,
        episode=episode,
        status=status,
        note=note,
    )


def download(ctx: JobContext, payload: dict) -> None:
    vid = int(payload["video_id"])
    with session_scope() as s:
        video = s.get(Video, vid)
        if video is None:
            ctx.log("video no longer exists")
            return
        if video.status not in (VideoStatus.QUEUED, VideoStatus.NEW):
            ctx.log(f"video is {video.status}, nothing to do")
            return
        app = load_settings(s)
        channel = video.channel
        options = download_options(app, channel)
        video.status = VideoStatus.DOWNLOADING
        video.attempts = (video.attempts or 0) + 1
        video.last_attempt_at = datetime.now()
        video.error = None
        attempts = video.attempts
        video_id, title, season, episode = video.video_id, video.title, video.season, video.episode
        # Set aside from the listing (a title filter) then asked for: its metadata was never read.
        unread = video.upload_date is None
        duration = video.duration
        channel_name, channel_id = channel.name, channel.id
    ctx.logger.extra.update({"channel": channel_name, "video_id": video_id})
    if season is None or episode is None:
        season = date.today().year
        with session_scope() as s:
            episode = naming.next_episode_number(s, channel_id, season)
            s.get(Video, vid).season = season
            s.get(Video, vid).episode = episode
    yt = rt.youtube(app)
    incoming = library.incoming_dir(rt.incoming_dir, video_id)
    library.cleanup_incoming(incoming)
    ctx.log(f"downloading {video_id} ({title}) as S{season}E{episode:03d}, format {options.max_height}p")

    def progress(d: dict) -> None:
        if d.get("status") == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            done = d.get("downloaded_bytes") or 0
            rt.progress[video_id] = {
                "title": title,
                "channel": channel_name,
                "ratio": (done / total) if total else 0.0,
                "speed": d.get("speed") or 0,
                "eta": d.get("eta"),
                "status": "downloading",
            }
            if total:
                metrics.DOWNLOAD_PROGRESS.labels(video_id=video_id).set(done / total)
        elif d.get("status") == "finished":
            rt.progress[video_id] = {
                "title": title,
                "channel": channel_name,
                "ratio": 1.0,
                "status": "processing",
            }

    rt.progress[video_id] = {"title": title, "channel": channel_name, "ratio": 0.0, "status": "starting"}
    try:
        library.check_space(rt.incoming_dir, library.space_needed(duration, options.max_height))
        result = yt.download(video_id, incoming, options, progress=progress, logger=ctx.logger)
        if unread:
            season, episode = _complete_metadata(vid, channel_id, result.video_info, season)
        basename = naming.episode_basename(channel_name, season, episode, title, video_id)
        ext = result.video_path.suffix.lstrip(".") or "mp4"
        rel = naming.episode_relpath(channel_name, season, basename, ext)
        final = rt.media_dir / rel
        # Sidecars first: a Plex scan that catches the video alone indexes the episode without its
        # thumbnail and does not look for it again.
        if result.thumbnail_path:
            library.move_into_library(result.thumbnail_path, final.with_name(f"{basename}.jpg"))
        for sub in result.subtitle_paths:
            lang = sub.name[len(video_id) + 1 : -4]  # <id>.<lang>.srt
            library.move_into_library(sub, final.with_name(f"{basename}.{lang}.srt"))
        library.move_into_library(result.video_path, final)
        size = final.stat().st_size
        with session_scope() as s:
            video = s.get(Video, vid)
            video.status = VideoStatus.DONE
            video.file_path = rel
            video.size = size
            video.downloaded_at = datetime.now()
            video.error = None
            channel = s.get(Channel, channel_id)
            if library.ensure_poster(rt.media_dir, channel):
                channel.poster_synced = True
            enqueue_plex_sync(s, channel, delay=app.plex_sync_debounce)
        metrics.DOWNLOADS.labels(channel=channel_name, status="ok").inc()
        metrics.DOWNLOAD_BYTES.labels(channel=channel_name).inc(size)
        ctx.log(f"saved {rel} ({size / 1e6:.1f} MB)")
        if app.ntfy_on_new:
            ok = ntfy(
                app,
                f"{channel_name}",
                f"{title}\nS{season}E{episode:03d}",
                tags="tv",
                click=f"https://www.youtube.com/watch?v={video_id}",
            )
            metrics.NOTIFICATIONS.labels(status="ok" if ok else "error").inc()
    except VideoUnavailable as exc:
        with session_scope() as s:
            video = s.get(Video, vid)
            video.status = VideoStatus.IGNORED
            video.note = str(exc)[:200]
            video.error = str(exc)[:1000]
        metrics.DOWNLOADS.labels(channel=channel_name, status="unavailable").inc()
        ctx.log(f"unavailable, ignored: {str(exc)[:200]}")
    except Exception as exc:
        with session_scope() as s:
            video = s.get(Video, vid)
            video.status = VideoStatus.FAILED
            video.error = str(exc)[:2000]
        metrics.DOWNLOADS.labels(channel=channel_name, status="error").inc()
        if app.ntfy_on_error and attempts >= app.max_attempts:
            ntfy(
                app,
                f"plextube: download failed ({channel_name})",
                f"{title}\n{str(exc)[:300]}",
                tags="x",
                priority=4,
            )
        raise
    finally:
        rt.progress.pop(video_id, None)
        try:
            metrics.DOWNLOAD_PROGRESS.remove(video_id)
        except KeyError:
            pass
        library.cleanup_incoming(incoming)


def _complete_metadata(vid: int, channel_id: int, info: VideoInfo, season: int) -> tuple[int, int]:
    """Fill what the listing did not tell from the downloaded video's info, and move the episode to
    the season of its upload year (it got the current year's). Returns its season and episode."""
    with session_scope() as s:
        video = s.get(Video, vid)
        video.description = video.description or info.description
        video.upload_date = info.upload_date
        video.duration = video.duration or info.duration
        video.thumbnail_url = video.thumbnail_url or info.thumbnail
        if info.upload_date and info.upload_date.year != season:
            video.season = info.upload_date.year
            video.episode = naming.next_episode_number(s, channel_id, video.season)
        return video.season, video.episode


def plex_sync(ctx: JobContext, payload: dict) -> None:
    channel_id = int(payload["channel_id"])
    empty_trash = bool(payload.get("empty_trash"))
    with session_scope() as s:
        channel = s.get(Channel, channel_id)
        if channel is None:
            ctx.log("channel no longer exists")
            return
        servers = s.execute(select(PlexServer).where(PlexServer.enabled.is_(True))).scalars().all()
        server_ids = [srv.id for srv in servers]
        has_media = any(v.status in (VideoStatus.DONE, VideoStatus.DELETED) for v in channel.videos)
    if not server_ids:
        ctx.log("no Plex server configured")
        return
    if not has_media:
        ctx.log("nothing downloaded for this channel yet, nothing to sync")
        return
    ctx.logger.extra["channel"] = channel.name
    errors = 0
    retry = False
    for sid in server_ids:
        try:
            if sync_server(ctx, sid, channel_id, empty_trash) == _retry_later:
                retry = True
        except PlexError as exc:
            errors += 1
            with session_scope() as s:
                srv = s.get(PlexServer, sid)
                srv.last_error = str(exc)[:1000]
                name = srv.name
            metrics.PLEX_SYNC.labels(server=name, status="error").inc()
            ctx.log(f"[{name}] error: {exc}", logging.WARNING)
    if errors == len(server_ids):
        raise PlexError("sync failed on every Plex server")
    if retry:
        with session_scope() as s:
            channel = s.get(Channel, channel_id)
            if channel and enqueue_plex_sync(s, channel, delay=RESYNC_DELAY):
                ctx.log(f"episodes still missing in Plex, another sync queued in {RESYNC_DELAY // 60} min")


RESYNC_DELAY = 900


def sync_server(ctx: JobContext, server_id: int, channel_id: int, empty_trash: bool) -> None:
    with session_scope() as s:
        srv = s.get(PlexServer, server_id)
        channel = s.get(Channel, channel_id)
        token = rt.crypto.decrypt(srv.token_enc)
        url, name, prefix = srv.url, srv.name, srv.path_prefix.rstrip("/")
        section_id, section_title = srv.section_id, srv.section_title
        folder = naming.channel_folder(channel.name)
        description = channel.description or ""
        avatar_url = channel.avatar_url
        videos = [
            (v.id, v.file_path, v.title, v.description or "", v.upload_date)
            for v in channel.videos
            if v.status == VideoStatus.DONE and v.file_path
        ]
        items = {
            pi.video_id: pi.id
            for pi in s.execute(select(PlexItem).where(PlexItem.server_id == server_id)).scalars()
        }
    with PlexClient(url, token) as client:
        section = client.section(section_id) if section_id else None
        if section is None:
            section = client.find_section(section_title)
            if section is None:
                raise PlexError(f"library '{section_title}' not found on {name}")
            with session_scope() as s:
                s.get(PlexServer, server_id).section_id = section.key
        # A path-limited refresh is silently ignored unless the server has automatic/partial scans
        # enabled, so refresh the whole (small) YouTube section and wait for the scan to finish.
        ctx.log(f"[{name}] scanning library '{section.title}'")
        client.refresh(section.key)
        if not client.wait_refresh(section.key):
            ctx.log(f"[{name}] scan still running after timeout, continuing")
        # Partial scans do not raise the section's "refreshing" flag: poll for the show instead.
        show = _wait_for_show(client, section.key, folder, _plex_path(prefix, folder))
        if show is None:
            ctx.log(
                f"[{name}] show '{folder}' not found in library after {SHOW_WAIT}s (nothing scanned yet?)"
            )
            if empty_trash:
                client.empty_trash(section.key)
            return _retry_later
        if description and (show.summary or "") != description:
            client.update(section.key, show.rating_key, SHOW, {"summary": description})
        if not show.thumb and avatar_url:
            poster = rt.media_dir / folder / "poster.jpg"
            if poster.exists():
                try:
                    client.upload_poster(show.rating_key, poster.read_bytes())
                except PlexError as exc:
                    ctx.log(f"[{name}] poster upload failed: {exc}")
        wanted = {_plex_path(prefix, fp) for _, fp, *_ in videos}
        by_file = _wait_for_episodes(client, show.rating_key, wanted)
        synced = missing = 0
        now = datetime.now()
        for vid, file_path, title, desc, upload_date in videos:
            ep = by_file.get(_plex_path(prefix, file_path))
            if ep is None:
                missing += 1
                continue
            with session_scope() as s:
                item = s.get(PlexItem, items[vid]) if vid in items else None
                needs_update = item is None or item.synced_at is None or item.rating_key != ep.rating_key
                if needs_update:
                    fields = {"title": title, "summary": desc}
                    if upload_date:
                        fields["originallyAvailableAt"] = upload_date.isoformat()
                    client.update(section.key, ep.rating_key, EPISODE, fields)
                    synced += 1
                if not ep.thumb and file_path:
                    thumb = (rt.media_dir / file_path).with_suffix(".jpg")
                    _ensure_thumb(client, ctx, name, ep.rating_key, thumb, title)
                if item is None:
                    item = PlexItem(video_id=vid, server_id=server_id, rating_key=ep.rating_key)
                    s.add(item)
                item.rating_key = ep.rating_key
                item.show_rating_key = show.rating_key
                item.synced_at = now
                item.view_count = ep.view_count
                item.last_viewed_at = ep.last_viewed_at
        if empty_trash:
            client.empty_trash(section.key)
        with session_scope() as s:
            srv = s.get(PlexServer, server_id)
            srv.last_ok = now
            srv.last_error = None
    metrics.PLEX_SYNC.labels(server=name, status="ok").inc()
    ctx.log(f"[{name}] {synced} episode(s) updated, {missing} not (yet) in Plex, {len(videos)} total")
    return _retry_later if missing else None


SHOW_WAIT = 90
EPISODES_WAIT = 60
_retry_later = "retry"


def _ensure_thumb(client: PlexClient, ctx: JobContext, name: str, rating_key: str, thumb, title: str):
    """Plex indexed the episode without its sidecar .jpg: make it re-read the file, else upload it.

    An uploaded poster is not selected automatically on an item managed by the Personal Media agent,
    hence the explicit selection.
    """
    if not thumb.exists():
        return
    try:
        client.refresh_item(rating_key)
        time.sleep(3)
        item = client.item(rating_key)
        if item is not None and item.thumb:
            ctx.log(f"[{name}] thumbnail picked up for {title}")
            return
        client.upload_poster(rating_key, thumb.read_bytes())
        uploaded = [
            p for p in client.posters(rating_key) if str(p.get("ratingKey", "")).startswith("media://")
        ]
        if uploaded:
            client.select_poster(rating_key, uploaded[-1]["ratingKey"])
        ctx.log(f"[{name}] thumbnail uploaded for {title}")
    except PlexError as exc:
        ctx.log(f"[{name}] thumbnail failed for {title}: {exc}")


def _wait_for_show(client: PlexClient, section_key: int, folder: str, path: str, timeout: int = SHOW_WAIT):
    deadline = time.monotonic() + timeout
    while True:
        show = client.find_show(section_key, folder, path)
        if show is not None or time.monotonic() >= deadline:
            return show
        time.sleep(5)


def _wait_for_episodes(
    client: PlexClient, show_key: str, wanted: set[str], timeout: int = EPISODES_WAIT
) -> dict:
    """Episodes of the show keyed by file path; keeps polling while some expected files are missing."""
    deadline = time.monotonic() + timeout
    while True:
        by_file = {f: ep for ep in client.episodes(show_key) for f in ep.files}
        if wanted <= set(by_file) or time.monotonic() >= deadline:
            return by_file
        time.sleep(5)


def _plex_path(prefix: str, file_path: str) -> str:
    import unicodedata

    return unicodedata.normalize("NFC", f"{prefix}/{file_path}")


def retention(ctx: JobContext, payload: dict) -> None:
    with session_scope() as s:
        app = load_settings(s)
        channel_ids = [c.id for c in s.execute(select(Channel)).scalars()]
        servers = [
            (srv.id, srv.name, srv.url, rt.crypto.decrypt(srv.token_enc))
            for srv in s.execute(select(PlexServer).where(PlexServer.enabled.is_(True))).scalars()
        ]
    total_deleted = 0
    for cid in channel_ids:
        with session_scope() as s:
            channel = s.get(Channel, cid)
            keep = channel.keep_last_n if channel.keep_last_n is not None else app.default_keep_last_n
            days = (
                channel.delete_after_watched_days
                if channel.delete_after_watched_days is not None
                else app.default_delete_after_watched_days
            )
            if not keep and not days:
                continue
            done = sorted(
                (v for v in channel.videos if v.status == VideoStatus.DONE),
                key=lambda v: (v.season or 0, v.episode or 0),
                reverse=True,
            )
            to_delete: dict[int, str] = {}
            if keep and len(done) > keep:
                for v in done[keep:]:
                    to_delete[v.id] = f"retention: beyond the last {keep}"
            if days and done:
                _refresh_view_state(ctx, s, servers, channel, done)
                limit = datetime.now() - timedelta(days=days)
                for v in done:
                    viewed = [pi.last_viewed_at for pi in v.plex_items if pi.view_count and pi.last_viewed_at]
                    if viewed and max(viewed) < limit:
                        to_delete.setdefault(v.id, f"retention: watched {max(viewed):%Y-%m-%d}")
            for v in done:
                if v.id in to_delete:
                    n = library.delete_video_files(rt.media_dir, v)
                    v.status = VideoStatus.DELETED
                    v.note = to_delete[v.id]
                    ctx.log(f"{channel.name}: deleted {v.code} {v.title} ({n} files, {to_delete[v.id]})")
                    total_deleted += 1
            if to_delete:
                enqueue_plex_sync(s, channel, empty_trash=True)
    ctx.log(f"retention done, {total_deleted} video(s) deleted")


def _refresh_view_state(
    ctx: JobContext, s: Session, servers: list, channel: Channel, videos: list[Video]
) -> None:
    folder = naming.channel_folder(channel.name)
    for sid, name, url, token in servers:
        show_key = next(
            (
                pi.show_rating_key
                for v in videos
                for pi in v.plex_items
                if pi.server_id == sid and pi.show_rating_key
            ),
            None,
        )
        try:
            with PlexClient(url, token) as client:
                if show_key is None:
                    srv = s.get(PlexServer, sid)
                    section = (
                        client.section(srv.section_id)
                        if srv.section_id
                        else client.find_section(srv.section_title)
                    )
                    show = client.find_show(section.key, folder) if section else None
                    if show is None:
                        continue
                    show_key = show.rating_key
                by_key = {ep.rating_key: ep for ep in client.episodes(show_key)}
        except PlexError as exc:
            ctx.log(f"[{name}] cannot read view state: {exc}", logging.WARNING)
            continue
        for v in videos:
            for pi in v.plex_items:
                if pi.server_id == sid and pi.rating_key in by_key:
                    ep = by_key[pi.rating_key]
                    pi.view_count = ep.view_count
                    pi.last_viewed_at = ep.last_viewed_at


def plex_cleanup(ctx: JobContext, payload: dict) -> None:
    with session_scope() as s:
        servers = [
            (srv.name, srv.url, rt.crypto.decrypt(srv.token_enc), srv.section_id, srv.section_title)
            for srv in s.execute(select(PlexServer).where(PlexServer.enabled.is_(True))).scalars()
        ]
    for name, url, token, section_id, section_title in servers:
        try:
            with PlexClient(url, token) as client:
                section = client.section(section_id) if section_id else client.find_section(section_title)
                if section is None:
                    ctx.log(f"[{name}] library not found")
                    continue
                client.refresh(section.key)
                client.wait_refresh(section.key)
                client.empty_trash(section.key)
                ctx.log(f"[{name}] library rescanned, trash emptied")
        except PlexError as exc:
            ctx.log(f"[{name}] cleanup failed: {exc}")


def posters(ctx: JobContext, payload: dict) -> None:
    with session_scope() as s:
        channels = s.execute(select(Channel)).scalars().all()
        n = 0
        for c in channels:
            if library.ensure_poster(rt.media_dir, c, force=bool(payload.get("force"))):
                c.poster_synced = True
                n += 1
    ctx.log(f"{n} poster(s) written")


HANDLERS = {
    JOB_CHECK: check_channel,
    JOB_DOWNLOAD: download,
    JOB_PLEX_SYNC: plex_sync,
    JOB_RETENTION: retention,
    JOB_POSTERS: posters,
    JOB_PLEX_CLEANUP: plex_cleanup,
}
