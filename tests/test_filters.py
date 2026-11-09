from datetime import date

from plextube.db.models import Channel, Job, JobStatus, Video, VideoStatus
from plextube.runtime import rt
from plextube.services import filters, jobs
from plextube.services.jobs import JobContext
from plextube.services.youtube import FlatEntry, VideoInfo

PODCAST = "[Podcast] · La chute de CoreWeave en Bourse, un avertissement pour le secteur de l'IA ?"


def _channel(db, name="Les Echos", **kw):
    c = Channel(url="u", youtube_id=f"UC{name}", name=name, **kw)
    db.add(c)
    db.flush()
    return c


def test_title_filter():
    c = Channel(title_exclude=r"^\[Podcast\].+")
    f = filters.TitleFilter.of(c)
    assert f.reason(PODCAST) == r"title filter: matches ^\[Podcast\].+"
    assert f.reason("[podcast] lower case too") is not None
    assert f.reason("Un reportage sur un [Podcast]") is None  # anchored
    assert f.reason("La Bourse en direct") is None

    f = filters.TitleFilter.of(Channel(title_include="interview\n\n  ^Débat ", title_exclude="bande-annonce"))
    assert [p.pattern for p in f.include] == ["interview", "^Débat"]
    assert f.reason("Grande INTERVIEW du jour") is None
    assert f.reason("Débat : la dette") is None
    assert f.reason("La météo") == "title filter: matches no 'download only' pattern"
    assert f.reason("Interview : bande-annonce") == "title filter: matches bande-annonce"
    assert not filters.TitleFilter.of(Channel())


def test_normalize_and_errors():
    assert filters.normalize("  a \r\n\r\n b\n") == "a\nb"
    assert filters.normalize(" \n ") is None
    assert filters.errors(r"^\[Podcast\]") == []
    (err,) = filters.errors("ok\n([")
    assert err.startswith("([: ")


class FakeYoutube:
    def __init__(self, entries, infos):
        self.entries, self.infos, self.fetched = entries, infos, []

    def iter_entries(self, url, limit):
        yield from self.entries

    def fetch_info(self, video_id):
        self.fetched.append(video_id)
        return self.infos[video_id]


def _entry(vid, title):
    return FlatEntry(vid, title, f"https://youtu.be/{vid}", 60, None, f"https://i.ytimg.com/vi/{vid}/hq.jpg")


def _info(vid, title):
    return VideoInfo(vid, title, "d", date(2026, 11, 1), 60, 1920, 1080, None, "w", "thumb", "UC")


def test_check_sets_filtered_videos_aside(clean_db, monkeypatch):
    c = _channel(clean_db, title_exclude=r"^\[Podcast\]", backfill_mode="last_n", backfill_value="5")
    clean_db.commit()
    yt = FakeYoutube(
        [_entry("pod1", PODCAST), _entry("vid1", "Le journal"), _entry("vid2", "")],
        {"vid1": _info("vid1", "Le journal"), "vid2": _info("vid2", "[Podcast] sans titre en liste")},
    )
    monkeypatch.setattr(rt, "youtube", lambda app: yt)
    jobs.check_channel(JobContext(0, jobs.JOB_CHECK), {"channel_id": c.id, "backfill": True})
    # the listing's title is enough: no metadata request for pod1
    assert yt.fetched == ["vid1", "vid2"]
    clean_db.expire_all()
    videos = {v.video_id: v for v in clean_db.query(Video).filter_by(channel_id=c.id)}
    assert videos["pod1"].status == VideoStatus.IGNORED
    assert videos["pod1"].note == r"title filter: matches ^\[Podcast\]"
    assert videos["pod1"].thumbnail_url == "https://i.ytimg.com/vi/pod1/hq.jpg"
    assert videos["pod1"].episode is None
    assert videos["vid2"].status == VideoStatus.IGNORED and filters.is_filtered(videos["vid2"])
    assert videos["vid1"].status == VideoStatus.QUEUED and videos["vid1"].episode == 1


def test_reapply(clean_db):
    c = _channel(clean_db)

    def video(vid, title, status, note=None, episode=None):
        v = Video(
            video_id=vid,
            channel_id=c.id,
            title=title,
            status=status,
            note=note,
            season=2026 if episode else None,
            episode=episode,
        )
        clean_db.add(v)
        return v

    video("new", "[Podcast] waiting", VideoStatus.NEW, episode=1)
    video("failed", "[Podcast] failed", VideoStatus.FAILED, episode=2)
    video("done", "[Podcast] downloaded", VideoStatus.DONE, episode=3)
    video("forced", "[Podcast] asked anyway", VideoStatus.QUEUED, note="title filter: matches x", episode=4)
    video("keep", "Le journal", VideoStatus.NEW, episode=5)
    clean_db.flush()
    c.title_exclude = r"^\[Podcast\]"
    done = filters.reapply(clean_db, c)
    assert (done.ignored, done.restored, done.released) == (2, 0, 0)
    statuses = {v.video_id: v.status for v in c.videos}
    assert statuses == {
        "new": "ignored",
        "failed": "ignored",
        "done": "done",
        "forced": "queued",
        "keep": "new",
    }

    # a check set this one aside from the listing (no episode number)
    video("listed", "[Podcast] seen by a check", VideoStatus.IGNORED, note="title filter: matches y")
    video("short", "[Podcast] short", VideoStatus.IGNORED, note="short")
    clean_db.flush()
    clean_db.refresh(c)
    c.title_exclude = None
    done = filters.reapply(clean_db, c)
    clean_db.flush()
    assert (done.ignored, done.restored, done.released) == (0, 2, 1)
    statuses = {v.video_id: v.status for v in clean_db.query(Video).filter_by(channel_id=c.id)}
    assert statuses == {
        "new": "queued",
        "failed": "queued",
        "done": "done",
        "forced": "queued",
        "keep": "new",
        "short": "ignored",
    }
    queued = {j.dedupe_key for j in clean_db.query(Job).filter_by(status=JobStatus.QUEUED)}
    assert queued == {f"download:{v.id}" for v in c.videos if v.video_id in ("new", "failed")}


def test_download_of_a_filtered_video_reads_its_metadata(clean_db, media_dir, monkeypatch):
    from plextube.services.youtube import DownloadResult

    c = _channel(clean_db, name="Meta")
    clean_db.add(Video(video_id="old", channel_id=c.id, title="t", status="done", season=2025, episode=4))
    # what the manual Download of a video set aside from the listing leaves: current year, no date
    v = Video(video_id="pod", channel_id=c.id, title="[Podcast] x", status="queued", season=2026, episode=1)
    clean_db.add(v)
    clean_db.commit()

    class Downloader:
        def download(self, video_id, dest, options, progress=None, logger=None):
            dest.mkdir(parents=True, exist_ok=True)
            (dest / f"{video_id}.mp4").write_bytes(b"video")
            info = {"id": video_id, "title": "[Podcast] x", "upload_date": "20250310", "description": "D"}
            return DownloadResult(dest / f"{video_id}.mp4", None, [], info)

    monkeypatch.setattr(rt, "youtube", lambda app: Downloader())
    jobs.download(JobContext(0, jobs.JOB_DOWNLOAD), {"video_id": v.id})
    clean_db.expire_all()
    v = clean_db.get(Video, v.id)
    assert (v.status, v.season, v.episode) == ("done", 2025, 5)
    assert v.upload_date == date(2025, 3, 10) and v.description == "D"
    assert v.file_path == "Meta/Season 2025/Meta - S2025E005 - [Podcast] x [pod].mp4"
    assert (media_dir / v.file_path).exists()


def test_download_refused_early_without_space(clean_db, media_dir, monkeypatch):
    from plextube.services import library

    c = _channel(clean_db, name="Full")
    v = Video(
        video_id="big", channel_id=c.id, title="t", status="queued", season=2026, episode=1, duration=3600
    )
    clean_db.add(v)
    clean_db.commit()

    class Downloader:
        def download(self, *a, **kw):
            raise AssertionError("downloaded without room")

    monkeypatch.setattr(rt, "youtube", lambda app: Downloader())
    monkeypatch.setattr(library, "disk_usage", lambda p: (10**12, 10**9))
    import pytest

    with pytest.raises(library.NotEnoughSpace):
        jobs.download(JobContext(0, jobs.JOB_DOWNLOAD), {"video_id": v.id})
    clean_db.expire_all()
    v = clean_db.get(Video, v.id)
    assert v.status == "failed" and "not enough space" in v.error
