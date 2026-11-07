"""Minimal Plex Media Server client (JSON API) for library scans and metadata edits."""

from __future__ import annotations

import logging
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from urllib.parse import quote

import httpx

log = logging.getLogger("plextube.plex")

SHOW = 2
SEASON = 3
EPISODE = 4


class PlexError(Exception):
    pass


PLEX_WEB = "https://app.plex.tv/desktop/"


def web_url(machine_identifier: str, rating_key: str) -> str:
    """The item's page in Plex Web (app.plex.tv reaches the server through plex.tv)."""
    key = quote(f"/library/metadata/{rating_key}", safe="")
    return f"{PLEX_WEB}#!/server/{machine_identifier}/details?key={key}"


def app_url(machine_identifier: str, rating_key: str) -> str:
    """The episode's page in the Plex app (the plex:// scheme the mobile apps register)."""
    key = quote(f"/library/metadata/{rating_key}", safe="")
    return f"plex://preplay/?metadataKey={key}&metadataType={EPISODE}&server={machine_identifier}"


@dataclass
class Section:
    key: int
    title: str
    type: str
    refreshing: bool
    locations: list[str] = field(default_factory=list)


@dataclass
class Item:
    rating_key: str
    title: str
    summary: str | None
    thumb: str | None
    files: list[str]
    view_count: int
    last_viewed_at: datetime | None
    parent_rating_key: str | None = None
    grandparent_rating_key: str | None = None
    locations: list[str] = field(default_factory=list)


def _norm(path: str) -> str:
    return unicodedata.normalize("NFC", path)


def _loose(title: str) -> str:
    """Letters and digits only: Plex's TV scanner rewrites folder names ("P.A.U.L" -> "P a U L")."""
    return "".join(ch for ch in _norm(title).casefold() if ch.isalnum())


class PlexClient:
    def __init__(self, base_url: str, token: str, timeout: float = 30.0):
        self.base_url = base_url.rstrip("/")
        self._client = httpx.Client(
            base_url=self.base_url,
            timeout=timeout,
            headers={
                "X-Plex-Token": token,
                "Accept": "application/json",
                "X-Plex-Product": "plextube",
                "X-Plex-Version": "1",
                "X-Plex-Client-Identifier": "plextube",
                "X-Plex-Device-Name": "plextube",
            },
        )

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> PlexClient:
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # ----- low level -----------------------------------------------------------------------------
    def _request(self, method: str, path: str, **kwargs) -> Any:
        try:
            resp = self._client.request(method, path, **kwargs)
        except httpx.HTTPError as exc:
            raise PlexError(f"{method} {path}: {exc}") from exc
        if resp.status_code == 401:
            raise PlexError("unauthorized: check the Plex token")
        if resp.status_code >= 400:
            raise PlexError(f"{method} {path}: HTTP {resp.status_code} {resp.text[:200]}")
        if not resp.content:
            return {}
        ctype = resp.headers.get("content-type", "")
        if "json" in ctype:
            return resp.json()
        return resp.text

    def _container(self, path: str, **params) -> dict:
        data = self._request("GET", path, params=params)
        if isinstance(data, dict):
            return data.get("MediaContainer", {})
        return {}

    # ----- server --------------------------------------------------------------------------------
    def identity(self) -> dict:
        mc = self._container("/identity")
        if not mc.get("machineIdentifier"):
            raise PlexError("unexpected answer from /identity (not a Plex server?)")
        return {"machineIdentifier": mc.get("machineIdentifier"), "version": mc.get("version")}

    def sections(self) -> list[Section]:
        mc = self._container("/library/sections")
        out = []
        for d in mc.get("Directory", []) or []:
            out.append(
                Section(
                    key=int(d["key"]),
                    title=d.get("title", ""),
                    type=d.get("type", ""),
                    refreshing=bool(d.get("refreshing")),
                    locations=[loc.get("path", "") for loc in d.get("Location", []) or []],
                )
            )
        return out

    def find_section(self, title: str) -> Section | None:
        for s in self.sections():
            if s.title.lower() == title.lower():
                return s
        return None

    def section(self, key: int) -> Section | None:
        for s in self.sections():
            if s.key == key:
                return s
        return None

    # ----- scanning ------------------------------------------------------------------------------
    def refresh(self, section_key: int, path: str | None = None) -> None:
        params = {"path": path} if path else {}
        self._request("GET", f"/library/sections/{section_key}/refresh", params=params)

    def is_refreshing(self, section_key: int) -> bool:
        s = self.section(section_key)
        return bool(s and s.refreshing)

    def wait_refresh(self, section_key: int, timeout: float = 180.0, interval: float = 2.0) -> bool:
        import time

        deadline = time.monotonic() + timeout
        time.sleep(1.0)
        while time.monotonic() < deadline:
            if not self.is_refreshing(section_key):
                return True
            time.sleep(interval)
        return False

    def empty_trash(self, section_key: int) -> None:
        self._request("PUT", f"/library/sections/{section_key}/emptyTrash")

    # ----- items ---------------------------------------------------------------------------------
    def find_show(self, section_key: int, title: str, path: str | None = None) -> Item | None:
        """The show created from folder `title` (its full path is `path` on the Plex server).

        Plex's TV scanner derives the title from the folder name but rewrites punctuation and case
        ("La chaîne de P.A.U.L" -> "La Chaîne De P a U L", "Underscore_" -> "Underscore"), so an
        exact match is tried first, then a loose one confirmed by the show's folder when known.
        """
        shows = self._container(f"/library/sections/{section_key}/all", type=SHOW).get("Metadata") or []
        wanted = _norm(title).casefold()
        for m in shows:
            if _norm(m.get("title", "")).casefold() == wanted:
                return _item(m)
        loose = _loose(title)
        for m in shows:
            if _loose(m.get("title", "")) != loose:
                continue
            item = self.item(str(m.get("ratingKey")))
            if item is not None and (path is None or _norm(path) in item.locations):
                return item
        return None

    def episodes(self, show_rating_key: str) -> list[Item]:
        mc = self._container(f"/library/metadata/{show_rating_key}/allLeaves")
        return [_item(m) for m in mc.get("Metadata", []) or []]

    def item(self, rating_key: str) -> Item | None:
        mc = self._container(f"/library/metadata/{rating_key}")
        metas = mc.get("Metadata", []) or []
        return _item(metas[0]) if metas else None

    def update(
        self, section_key: int, rating_key: str, type_id: int, fields: dict[str, str], lock: bool = True
    ):
        # Same form as Plex Web: <field>.value=... (a bare <field>= is ignored for dates)
        params: dict[str, str | int] = {"type": type_id, "id": rating_key}
        for k, v in fields.items():
            params[f"{k}.value"] = v
            if lock:
                params[f"{k}.locked"] = 1
        self._request("PUT", f"/library/sections/{section_key}/all", params=params)

    def refresh_item(self, rating_key: str) -> None:
        """Re-read the item's metadata and local assets (the sidecar .jpg) from disk."""
        self._request("PUT", f"/library/metadata/{rating_key}/refresh")

    def posters(self, rating_key: str) -> list[dict]:
        return self._container(f"/library/metadata/{rating_key}/posters").get("Metadata") or []

    def select_poster(self, rating_key: str, poster_key: str) -> None:
        self._request("PUT", f"/library/metadata/{rating_key}/poster", params={"url": poster_key})

    def upload_poster(self, rating_key: str, data: bytes, content_type: str = "image/jpeg") -> None:
        self._request(
            "POST",
            f"/library/metadata/{rating_key}/posters",
            content=data,
            headers={"Content-Type": content_type},
        )


def _item(m: dict) -> Item:
    files = []
    for media in m.get("Media", []) or []:
        for part in media.get("Part", []) or []:
            if part.get("file"):
                files.append(_norm(part["file"]))
    lv = m.get("lastViewedAt")
    return Item(
        rating_key=str(m.get("ratingKey")),
        title=m.get("title", ""),
        summary=m.get("summary"),
        thumb=m.get("thumb"),
        files=files,
        view_count=int(m.get("viewCount") or 0),
        last_viewed_at=datetime.fromtimestamp(lv) if lv else None,
        parent_rating_key=str(m["parentRatingKey"]) if m.get("parentRatingKey") else None,
        grandparent_rating_key=str(m["grandparentRatingKey"]) if m.get("grandparentRatingKey") else None,
        locations=[_norm(loc["path"]) for loc in m.get("Location", []) or [] if loc.get("path")],
    )
