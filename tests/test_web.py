import pytest
from fastapi.testclient import TestClient

from plextube.db.models import User
from plextube.main import create_app
from plextube.security import hash_password


@pytest.fixture(scope="module")
def client():
    app = create_app()
    return TestClient(app, follow_redirects=False)


@pytest.fixture(autouse=True)
def admin(db):
    if not db.query(User).filter_by(username="admin").first():
        db.add(User(username="admin", password_hash=hash_password("test-password")))
        db.commit()


def test_redirects_anonymous(client):
    r = client.get("/")
    assert r.status_code == 303 and r.headers["location"].startswith("/login")
    r = client.get("/channels", headers={"HX-Request": "true"})
    assert r.status_code == 401 and r.headers["HX-Redirect"] == "/login"


def test_login_and_pages(client):
    r = client.post("/login", data={"username": "admin", "password": "nope"})
    assert r.status_code == 401
    r = client.post("/login", data={"username": "admin", "password": "test-password", "next": "/channels"})
    assert r.status_code == 303 and r.headers["location"] == "/channels"
    cookie = r.cookies.get("pt_session")
    assert cookie
    for path in (
        "/",
        "/channels",
        "/channels?q=tech",
        "/channels/new",
        "/channels/import",
        "/activity",
        "/activity?status=failed&sort=duration&dir=asc",
        "/activity?sort=bogus",
        "/settings",
    ):
        r = client.get(path, cookies={"pt_session": cookie})
        assert r.status_code == 200, path
    r = client.get("/channels?q=zzz", cookies={"pt_session": cookie}, headers={"HX-Request": "true"})
    assert r.status_code == 200 and b"No channel matches" in r.content


def test_metrics_public(client):
    r = client.get("/metrics")
    assert r.status_code == 200 and b"plextube_videos" in r.content


def test_settings_ip_family(client, db):
    from plextube.settings_store import load_settings

    r = client.post("/login", data={"username": "admin", "password": "test-password"})
    cookie = r.cookies.get("pt_session")
    r = client.post("/settings", data={"ip_family": "ipv6"}, cookies={"pt_session": cookie})
    assert r.status_code == 303 and r.headers["location"] == "/settings"
    db.expire_all()
    assert load_settings(db).ip_family == "ipv6"
    r = client.post("/settings", data={"ip_family": "bogus"}, cookies={"pt_session": cookie})
    assert r.status_code == 303
    db.expire_all()
    assert load_settings(db).ip_family == "ipv6"
    r = client.get("/settings", cookies={"pt_session": cookie})
    assert b'<option value="ipv6" selected>' in r.content


def _login(client):
    r = client.post("/login", data={"username": "admin", "password": "test-password"})
    return {"pt_session": r.cookies.get("pt_session")}


def test_channel_title_filters(client, clean_db):
    from plextube.db.models import Channel, Video

    c = Channel(url="u", youtube_id="UCechos", name="Les Echos")
    clean_db.add(c)
    clean_db.flush()
    clean_db.add(
        Video(video_id="p1", channel_id=c.id, title="[Podcast] x", status="new", season=2026, episode=1)
    )
    clean_db.commit()
    cookies = _login(client)
    form = {"name": "Les Echos", "enabled": "on", "title_exclude": "^\\[Podcast\\]\n(["}
    r = client.post(f"/channels/{c.id}/edit", data=form, cookies=cookies)
    assert r.status_code == 400
    assert b"invalid regular expression" in r.content and b"^\\[Podcast\\]\n([</textarea>" in r.content
    clean_db.expire_all()
    assert clean_db.get(Channel, c.id).title_exclude is None

    form["title_exclude"] = "^\\[Podcast\\]\n"
    r = client.post(f"/channels/{c.id}/edit", data=form, cookies=cookies)
    assert r.status_code == 303 and "1%20waiting%20video" in r.headers["set-cookie"]
    clean_db.expire_all()
    assert clean_db.get(Channel, c.id).title_exclude == "^\\[Podcast\\]"
    v = clean_db.query(Video).filter_by(video_id="p1").one()
    assert v.status == "ignored" and v.note == "title filter: matches ^\\[Podcast\\]"
    r = client.get(f"/channels/{c.id}/edit", cookies=cookies)
    assert b"^\\[Podcast\\]</textarea>" in r.content


def test_play_in_plex(client, clean_db):
    from plextube.db.models import Channel, PlexItem, PlexServer, Video
    from plextube.settings_store import load_settings

    srv = PlexServer(name="home", url="http://plex:32400", token_enc="x", path_prefix="/media")
    srv.machine_identifier = "abc123"
    c = Channel(url="u", youtube_id="UCplay", name="Play")
    clean_db.add_all([srv, c])
    clean_db.flush()
    v = Video(
        video_id="v1",
        channel_id=c.id,
        title="t",
        status="done",
        season=2026,
        episode=1,
        thumbnail_url="https://i.ytimg.com/vi/v1/hq.jpg",
    )
    clean_db.add(v)
    clean_db.flush()
    clean_db.add(PlexItem(video_id=v.id, server_id=srv.id, rating_key="42"))
    clean_db.commit()
    cookies = _login(client)
    pages = ("/", f"/channels/{c.id}", f"/videos/{v.id}")
    for path in pages:
        assert b"plex-play" not in client.get(path, cookies=cookies).content, path

    r = client.post("/settings", data={"play_app_links": "all"}, cookies=cookies)
    assert r.status_code == 303 and "Invalid%20value" in r.headers["set-cookie"]
    r = client.post("/settings", data={"play_server_id": "999"}, cookies=cookies)
    assert r.status_code == 303 and "Unknown%20Plex%20server" in r.headers["set-cookie"]
    r = client.post(
        "/settings", data={"play_server_id": str(srv.id), "play_app_links": "mobile"}, cookies=cookies
    )
    assert r.status_code == 303
    web = b"https://app.plex.tv/desktop/#!/server/abc123/details?key=%2Flibrary%2Fmetadata%2F42"
    app = b"plex://preplay/?metadataKey=%2Flibrary%2Fmetadata%2F42&amp;server=abc123"
    for path in pages:
        body = client.get(path, cookies=cookies).content
        assert b'class="plex-play' in body and b'href="' + web + b'"' in body, path
        assert b'data-app="' + app + b'" data-app-on="mobile"' in body, path
    assert client.get("/settings", cookies=cookies).content.count(b"selected>home<") == 1

    client.post(f"/settings/plex/{srv.id}/delete", cookies=cookies)
    clean_db.expire_all()
    assert load_settings(clean_db).play_server_id == 0


def test_new_channel_invalid_filter(client, clean_db):
    from plextube.db.models import Channel

    form = {
        "youtube_id": "UCnew",
        "kind": "channel",
        "url": "https://www.youtube.com/channel/UCnew",
        "name": "New one",
        "backfill_mode": "last_n",
        "backfill_n": "3",
        "title_exclude": "[",
        "keep_last_n": "7",
    }
    r = client.post("/channels", data=form, cookies=_login(client))
    assert r.status_code == 400 and b"Skip: invalid regular expression [" in r.content
    assert b'name="keep_last_n" min="0" value="7"' in r.content and b">[</textarea>" in r.content
    assert clean_db.query(Channel).filter_by(youtube_id="UCnew").count() == 0
    form["title_exclude"] = "^\\[Podcast\\]"
    r = client.post("/channels", data=form, cookies=_login(client))
    assert r.status_code == 303
    assert clean_db.query(Channel).filter_by(youtube_id="UCnew").one().title_exclude == "^\\[Podcast\\]"
