import httpx
import respx

from plextube.services.plex import EPISODE, PlexClient

BASE = "http://plex.test:32400"

SECTIONS = {
    "MediaContainer": {
        "Directory": [
            {
                "key": "5",
                "title": "TV Shows",
                "type": "show",
                "refreshing": False,
                "Location": [{"path": "/tv"}],
            },
            {
                "key": "7",
                "title": "YouTube",
                "type": "show",
                "refreshing": True,
                "Location": [{"path": "/yt"}],
            },
        ]
    }
}


@respx.mock
def test_sections_and_find():
    respx.get(f"{BASE}/library/sections").mock(return_value=httpx.Response(200, json=SECTIONS))
    with PlexClient(BASE, "tok") as c:
        s = c.find_section("youtube")
        assert s and s.key == 7 and s.locations == ["/yt"] and s.refreshing
        assert c.find_section("nope") is None
    req = respx.calls.last.request
    assert req.headers["X-Plex-Token"] == "tok"
    assert req.headers["Accept"] == "application/json"


@respx.mock
def test_show_episodes_update():
    respx.get(f"{BASE}/library/sections/7/all").mock(
        return_value=httpx.Response(
            200, json={"MediaContainer": {"Metadata": [{"ratingKey": "42", "title": "Techmoan"}]}}
        )
    )
    respx.get(f"{BASE}/library/metadata/42/allLeaves").mock(
        return_value=httpx.Response(
            200,
            json={
                "MediaContainer": {
                    "Metadata": [
                        {
                            "ratingKey": "99",
                            "title": "ep",
                            "viewCount": 2,
                            "lastViewedAt": 1700000000,
                            "Media": [{"Part": [{"file": "/yt/Techmoan/Season 2026/x.mp4"}]}],
                        }
                    ]
                }
            },
        )
    )
    put = respx.put(f"{BASE}/library/sections/7/all").mock(return_value=httpx.Response(200))
    refresh = respx.get(f"{BASE}/library/sections/7/refresh").mock(return_value=httpx.Response(200))
    with PlexClient(BASE, "tok") as c:
        show = c.find_show(7, "techmoan")
        assert show.rating_key == "42"
        eps = c.episodes("42")
        assert eps[0].files == ["/yt/Techmoan/Season 2026/x.mp4"] and eps[0].view_count == 2
        c.update(7, "99", EPISODE, {"title": "T", "summary": "S"})
        c.refresh(7, "/yt/Techmoan")
    params = dict(put.calls.last.request.url.params)
    assert params == {
        "type": "4",
        "id": "99",
        "title.value": "T",
        "title.locked": "1",
        "summary.value": "S",
        "summary.locked": "1",
    }
    assert refresh.calls.last.request.url.params["path"] == "/yt/Techmoan"


@respx.mock
def test_errors():
    import pytest

    from plextube.services.plex import PlexError

    respx.get(f"{BASE}/identity").mock(return_value=httpx.Response(401))
    with PlexClient(BASE, "bad") as c, pytest.raises(PlexError, match="unauthorized"):
        c.identity()


@respx.mock
def test_find_show_rewritten_title():
    # Plex's TV scanner turns the folder "La chaîne de P.A.U.L" into "La Chaîne De P a U L"
    respx.get(f"{BASE}/library/sections/7/all").mock(
        return_value=httpx.Response(
            200,
            json={
                "MediaContainer": {
                    "Metadata": [
                        {"ratingKey": "1", "title": "La Chaîne De Paul"},
                        {"ratingKey": "2", "title": "La Chaîne De P a U L"},
                    ]
                }
            },
        )
    )
    for rk, path in (("1", "/yt/La chaîne de Paul"), ("2", "/yt/La chaîne de P.A.U.L")):
        respx.get(f"{BASE}/library/metadata/{rk}").mock(
            return_value=httpx.Response(
                200,
                json={
                    "MediaContainer": {
                        "Metadata": [{"ratingKey": rk, "title": "x", "Location": [{"path": path}]}]
                    }
                },
            )
        )
    with PlexClient(BASE, "tok") as c:
        assert c.find_show(7, "La chaîne de P.A.U.L", "/yt/La chaîne de P.A.U.L").rating_key == "2"
        assert c.find_show(7, "La chaîne de P.A.U.L", "/yt/elsewhere") is None
        assert c.find_show(7, "la chaîne de p.a.u.l").rating_key == "1"
        assert c.find_show(7, "Nope", "/yt/Nope") is None


def test_play_urls():
    from plextube.services.plex import app_url, web_url

    assert (
        web_url("abc", "42")
        == "https://app.plex.tv/desktop/#!/server/abc/details?key=%2Flibrary%2Fmetadata%2F42"
    )
    assert (
        app_url("abc", "42")
        == "plex://preplay/?metadataKey=%2Flibrary%2Fmetadata%2F42&metadataType=4&server=abc"
    )
