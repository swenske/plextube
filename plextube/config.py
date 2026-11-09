"""Process configuration (environment / .env). Everything else lives in the database."""

from __future__ import annotations

import secrets
from functools import lru_cache
from pathlib import Path

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="PLEXTUBE_", env_file=".env", extra="ignore")

    secret_key: str = ""
    admin_user: str = "admin"
    admin_password: str | None = None
    data_dir: Path = Path("./data")
    media_dir: Path = Path("./media")
    # Where videos are downloaded and post-processed before moving into the library; default
    # <media_dir>/.incoming. A local path spares a network share the post-processing passes.
    incoming_dir: Path | None = None
    host: str = "0.0.0.0"
    port: int = 8080
    log_json: bool = False
    log_level: str = "INFO"
    bgutil_url: str | None = None
    db_url: str | None = None
    base_url: str = ""  # public URL of plextube, used in notifications (optional)
    # Update detection: the image whose tag is watched through the registry v2 API (anonymous for a
    # public project; credentials only for a private registry). PLEXTUBE_UPDATE_CHECK=0 disables it.
    update_check: bool = True
    image: str = "registry.sw-servers.net/swenske/plextube:latest"
    registry_user: str | None = None
    registry_password: str | None = None

    @field_validator("incoming_dir", mode="before")
    @classmethod
    def _empty_is_default(cls, value):
        return value or None  # PLEXTUBE_INCOMING_DIR= (empty) keeps the default, not the cwd

    @property
    def database_url(self) -> str:
        return self.db_url or f"sqlite:///{self.data_dir / 'plextube.db'}"

    def ensure_secret_key(self) -> str:
        """Return the secret key, generating and persisting one in data_dir if none is configured."""
        if self.secret_key:
            return self.secret_key
        path = self.data_dir / "secret.key"
        if path.exists():
            self.secret_key = path.read_text().strip()
        else:
            self.data_dir.mkdir(parents=True, exist_ok=True)
            self.secret_key = secrets.token_hex(32)
            path.write_text(self.secret_key)
            path.chmod(0o600)
        return self.secret_key


@lru_cache
def get_settings() -> Settings:
    s = Settings()
    s.data_dir.mkdir(parents=True, exist_ok=True)
    s.ensure_secret_key()
    return s
