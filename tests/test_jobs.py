from datetime import date

from plextube.db.models import Channel, Job, JobStatus, Video, VideoStatus
from plextube.services import jobs, library
from plextube.services.jobs import JobContext


def _channel(db, name="Chan", **kw):
    c = Channel(url="u", youtube_id=f"UC{name}", name=name, **kw)
    db.add(c)
    db.flush()
    return c


def test_enqueue_dedupe(clean_db):
    c = _channel(clean_db)
    assert jobs.enqueue_check(clean_db, c) is not None
    assert jobs.enqueue_check(clean_db, c) is None  # same queued key
    first = clean_db.query(Job).filter_by(dedupe_key=f"check:{c.id}").one()
    first.status = JobStatus.DONE
    clean_db.flush()
    assert jobs.enqueue_check(clean_db, c) is not None


def test_enqueue_download_sets_status(clean_db):
    c = _channel(clean_db, name="Dl")
    v = Video(video_id="vid1", channel_id=c.id, title="t", status=VideoStatus.NEW)
    clean_db.add(v)
    clean_db.flush()
    assert jobs.enqueue_download(clean_db, v) is not None
    assert v.status == VideoStatus.QUEUED
    v.status = VideoStatus.DONE
    assert jobs.enqueue_download(clean_db, v) is None


def test_retention_keep_last(clean_db, media_dir):
    c = _channel(clean_db, name="Keep", keep_last_n=2)
    for i in range(1, 5):
        rel = f"Keep/Season 2026/Keep - S2026E{i:03d} - t [v{i}].mp4"
        p = media_dir / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"x")
        p.with_suffix(".jpg").write_bytes(b"y")
        clean_db.add(
            Video(
                video_id=f"v{i}",
                channel_id=c.id,
                title="t",
                season=2026,
                episode=i,
                status=VideoStatus.DONE,
                file_path=rel,
                size=1,
                upload_date=date(2026, 1, i),
            )
        )
    clean_db.commit()
    jobs.retention(JobContext(0, "retention"), {})
    clean_db.expire_all()
    statuses = {v.video_id: v.status for v in clean_db.query(Video).filter_by(channel_id=c.id)}
    assert statuses == {"v1": "deleted", "v2": "deleted", "v3": "done", "v4": "done"}
    remaining = sorted(p.name for p in (media_dir / "Keep" / "Season 2026").iterdir())
    assert remaining == [
        "Keep - S2026E003 - t [v3].jpg",
        "Keep - S2026E003 - t [v3].mp4",
        "Keep - S2026E004 - t [v4].jpg",
        "Keep - S2026E004 - t [v4].mp4",
    ]
    assert clean_db.query(Job).filter_by(dedupe_key=f"plex_sync:{c.id}", status=JobStatus.QUEUED).count() == 1


def test_sidecar_files(media_dir, clean_db):
    c = _channel(clean_db, name="Side")
    rel = "Side/Season 2026/Side - S2026E001 - t [abc].mp4"
    p = media_dir / rel
    p.parent.mkdir(parents=True)
    for name in (
        p.name,
        p.name[:-4] + ".jpg",
        p.name[:-4] + ".fr.srt",
        "Side - S2026E0010 - other [abcd].mp4",
    ):
        (p.parent / name).write_bytes(b"")
    v = Video(video_id="abc", channel_id=c.id, title="t", file_path=rel)
    assert [f.name for f in library.sidecar_files(media_dir, v)] == [
        "Side - S2026E001 - t [abc].fr.srt",
        "Side - S2026E001 - t [abc].jpg",
        "Side - S2026E001 - t [abc].mp4",
    ]
