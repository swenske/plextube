"""Links of the play button shown on the thumbnails of the episodes Plex has."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db.models import PlexItem, PlexServer, Video, VideoStatus
from ..services.plex import app_url, web_url
from ..settings_store import PLAY_APP_LINKS, AppSettings


@dataclass
class PlayLink:
    web: str  # Plex Web, the link's href
    app: str  # Plex app, used instead on the devices `app_on` names (static/play.js)
    app_on: str  # a key of PLAY_APP_LINKS
    server: str


def play_links(db: Session, app: AppSettings, videos: Iterable[Video]) -> dict[int, PlayLink]:
    """Video id -> its play link, for the downloaded videos synced to the server of the play button."""
    if not app.play_server_id:
        return {}
    srv = db.get(PlexServer, app.play_server_id)
    if srv is None or not srv.machine_identifier:
        return {}
    ids = [v.id for v in videos if v.status == VideoStatus.DONE]
    if not ids:
        return {}
    app_on = app.play_app_links if app.play_app_links in PLAY_APP_LINKS else "ios"
    rows = db.execute(
        select(PlexItem.video_id, PlexItem.rating_key).where(
            PlexItem.server_id == srv.id, PlexItem.video_id.in_(ids)
        )
    )
    return {
        vid: PlayLink(
            web=web_url(srv.machine_identifier, key),
            app=app_url(srv.machine_identifier, key),
            app_on=app_on,
            server=srv.name,
        )
        for vid, key in rows
    }
