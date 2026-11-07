"""Application settings stored in the database (editable from the UI)."""

from __future__ import annotations

import json
from dataclasses import dataclass, field, fields
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from .db.models import Setting


@dataclass
class AppSettings:
    check_interval_minutes: int = 60
    check_limit: int = 30  # flat entries inspected per tab on an incremental check
    download_concurrency: int = 1
    default_max_height: int = 1080
    default_prefer_h264: bool = True
    subtitles_langs: str = "fr,en"
    auto_subs: bool = False
    sponsorblock_enabled: bool = True
    sponsorblock_categories: str = "sponsor,selfpromo,intro,outro,interaction"
    # Throttling (see README, "YouTube rate limits"): yt-dlp's `-t sleep` preset, with a longer pause
    # between requests since nobody waits for a background download.
    sleep_requests: float = 3.0
    sleep_interval: int = 10
    max_sleep_interval: int = 20
    sleep_subtitles: int = 5
    player_clients: str = ""
    # "auto" lets the libc choose; "ipv6" / "ipv4" bind yt-dlp's connections to one family (what
    # `--force-ipv6` / `--force-ipv4` do). See README, "YouTube refuses one of your addresses".
    ip_family: str = "auto"
    cookies_enabled: bool = False
    ntfy_url: str = ""
    ntfy_topic: str = ""
    ntfy_token: str = ""
    ntfy_on_new: bool = True
    ntfy_on_error: bool = True
    ntfy_on_update: bool = True
    default_backfill_n: int = 5
    default_keep_last_n: int = 0
    default_delete_after_watched_days: int = 0
    retention_hour: int = 4
    plex_sync_debounce: int = 30
    max_attempts: int = 3
    retry_failed_after_hours: int = 24
    # Play button on the thumbnails: the Plex server it opens the episode on (0 = no button), and the
    # devices where it opens the Plex app rather than Plex Web (PLAY_APP_LINKS).
    play_server_id: int = 0
    play_app_links: str = "ios"
    extra: dict = field(default_factory=dict)

    @property
    def subtitle_lang_list(self) -> list[str]:
        return [x.strip() for x in self.subtitles_langs.split(",") if x.strip()]

    @property
    def sponsorblock_category_list(self) -> list[str]:
        return [x.strip() for x in self.sponsorblock_categories.split(",") if x.strip()]

    @property
    def player_client_list(self) -> list[str]:
        return [x.strip() for x in self.player_clients.split(",") if x.strip()]

    @property
    def source_address(self) -> str | None:
        return IP_FAMILIES.get(self.ip_family)

    @property
    def ntfy_configured(self) -> bool:
        return bool(self.ntfy_url and self.ntfy_topic)


# ip_family -> yt-dlp source_address (None = not forced)
IP_FAMILIES: dict[str, str | None] = {"auto": None, "ipv4": "0.0.0.0", "ipv6": "::"}

# play_app_links -> where the play button opens the Plex app (elsewhere: Plex Web). Only Plex for
# iOS follows a plex:// link to the item: the desktop and Android apps take such links (plex://,
# intent://) but open on their home screen whatever they point to (tested 2026-11-07).
PLAY_APP_LINKS = {
    "web": "no device (Plex Web everywhere)",
    "ios": "iPhone and iPad",
}

FIELD_TYPES = {f.name: f.type for f in fields(AppSettings) if f.name != "extra"}


def load_settings(session: Session) -> AppSettings:
    rows = session.execute(select(Setting)).scalars().all()
    values: dict[str, Any] = {}
    for row in rows:
        if row.key in FIELD_TYPES:
            try:
                values[row.key] = json.loads(row.value)
            except ValueError:
                continue
    return AppSettings(**values)


def save_settings(session: Session, values: dict[str, Any]) -> AppSettings:
    for key, value in values.items():
        if key not in FIELD_TYPES:
            continue
        row = session.get(Setting, key)
        encoded = json.dumps(value)
        if row is None:
            session.add(Setting(key=key, value=encoded))
        else:
            row.value = encoded
    session.flush()
    return load_settings(session)


def coerce(key: str, raw: str | None, current: AppSettings) -> Any:
    """Convert a form value to the type of the settings field."""
    typ = FIELD_TYPES[key]
    if typ == "bool" or typ is bool:
        return raw in ("1", "true", "on", "yes")
    if raw is None:
        return getattr(current, key)
    raw = raw.strip()
    if typ == "int" or typ is int:
        return int(raw or 0)
    if typ == "float" or typ is float:
        return float(raw or 0)
    return raw
