from plextube.services import naming


def test_sanitize_removes_invalid_characters():
    assert naming.sanitize('A/B\\C:D*E?F"G<H>I|J') == "A B C D E F G H I J"
    assert naming.sanitize("  trailing dots... ") == "trailing dots"
    assert naming.sanitize("") == "untitled"
    assert naming.sanitize("x" * 300, max_len=10) == "xxxxxxxxxx"


def test_episode_names():
    base = naming.episode_basename("Techmoan", 2026, 7, "Why: the 8-track?", "abcdefghijk")
    assert base == "Techmoan - S2026E007 - Why the 8-track [abcdefghijk]"
    assert naming.episode_relpath("Techmoan", 2026, base, "mp4") == f"Techmoan/Season 2026/{base}.mp4"


def test_is_short():
    assert naming.is_short({"webpage_url": "https://www.youtube.com/shorts/abc"})
    assert naming.is_short(
        {"webpage_url": "https://youtube.com/watch?v=x", "duration": 45, "width": 1080, "height": 1920}
    )
    assert not naming.is_short(
        {"webpage_url": "https://youtube.com/watch?v=x", "duration": 45, "width": 1920, "height": 1080}
    )
    assert not naming.is_short(
        {"webpage_url": "https://youtube.com/watch?v=x", "duration": 600, "width": 1080, "height": 1920}
    )


def test_next_episode_number(clean_db):
    from plextube.db.models import Channel, Video

    c = Channel(url="u", youtube_id="UCtest", name="Test")
    clean_db.add(c)
    clean_db.flush()
    assert naming.next_episode_number(clean_db, c.id, 2026) == 1
    clean_db.add(Video(video_id="v1", channel_id=c.id, title="t", season=2026, episode=4))
    clean_db.add(Video(video_id="v2", channel_id=c.id, title="t", season=2025, episode=9))
    clean_db.flush()
    assert naming.next_episode_number(clean_db, c.id, 2026) == 5
    assert naming.next_episode_number(clean_db, c.id, 2024) == 1
