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
