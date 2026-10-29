from plextube.services import youtube
from plextube.settings_store import AppSettings


def test_build_format():
    assert (
        youtube.build_format(1080, True)
        == "bv*[vcodec^=avc1][height<=1080]+ba[ext=m4a]/bv*[height<=1080]+ba/b[height<=1080]/b"
    )
    assert youtube.build_format(None, False) == "bv*+ba/b/b"


def test_extract_video_id():
    assert youtube.extract_video_id("https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=1") == "dQw4w9WgXcQ"
    assert youtube.extract_video_id("https://youtu.be/dQw4w9WgXcQ") == "dQw4w9WgXcQ"
    assert youtube.extract_video_id("https://www.youtube.com/@handle") is None


def test_classify_unavailable():
    err = youtube._classify(
        Exception("ERROR: [youtube] x: Private video. Sign in if you've been granted access")
    )
    assert isinstance(err, youtube.VideoUnavailable)
    err = youtube._classify(Exception("HTTP Error 403: Forbidden"))
    assert isinstance(err, youtube.YoutubeError) and not isinstance(err, youtube.VideoUnavailable)


def test_to_video_info_dates():
    info = youtube._to_video_info({"id": "x", "title": "t", "upload_date": "20260102", "duration": 61.0})
    assert str(info.upload_date) == "2026-01-02"
    assert info.duration == 61


def test_base_opts_ip_family():
    def opts(**kw):
        return youtube.YoutubeService(AppSettings(**kw), None, "http://bgutil:4416").base_opts()

    assert "source_address" not in opts()
    assert opts(ip_family="ipv6")["source_address"] == "::"
    assert opts(ip_family="ipv4")["source_address"] == "0.0.0.0"
    assert opts(ip_family="bogus").get("source_address") is None
    assert opts()["extractor_args"]["youtubepot-bgutilhttp"] == {"base_url": ["http://bgutil:4416"]}
