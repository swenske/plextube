"""Process-wide singletons."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from .config import Settings, get_settings
from .security import Crypto
from .settings_store import AppSettings


class Runtime:
    def __init__(self) -> None:
        self.settings: Settings = get_settings()
        self.crypto = Crypto(self.settings.secret_key)
        self.progress: dict[str, dict] = {}  # video_id -> yt-dlp progress
        self.started_at = datetime.now()
        self.worker = None
        self.scheduler = None
        self.update = None  # services.update.UpdateInfo, refreshed by the scheduler

    @property
    def build(self) -> str:
        from .services.update import current_build

        return current_build()

    @property
    def media_dir(self) -> Path:
        return self.settings.media_dir

    @property
    def incoming_dir(self) -> Path:
        """Where videos are downloaded and post-processed before moving into the library."""
        return self.settings.incoming_dir or self.media_dir / ".incoming"

    @property
    def data_dir(self) -> Path:
        return self.settings.data_dir

    @property
    def cookies_path(self) -> Path:
        return self.settings.data_dir / "cookies.txt"

    def youtube(self, app: AppSettings):
        from .services.youtube import YoutubeService

        return YoutubeService(app, self.cookies_path, self.settings.bgutil_url)


rt = Runtime()
