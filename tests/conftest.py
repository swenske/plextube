from __future__ import annotations

import os
import tempfile
from pathlib import Path

import pytest

_TMP = Path(tempfile.mkdtemp(prefix="plextube-test-"))
os.environ["PLEXTUBE_DATA_DIR"] = str(_TMP / "data")
os.environ["PLEXTUBE_MEDIA_DIR"] = str(_TMP / "media")
os.environ["PLEXTUBE_SECRET_KEY"] = "test-secret"
os.environ["PLEXTUBE_ADMIN_PASSWORD"] = "test-password"

from plextube.db import models  # noqa: E402,F401
from plextube.db.base import Base, init_engine, session_scope  # noqa: E402
from plextube.runtime import rt  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def _engine():
    engine = init_engine(rt.settings.database_url)
    Base.metadata.create_all(engine)
    yield engine


@pytest.fixture
def db():
    with session_scope() as s:
        yield s


@pytest.fixture
def media_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(rt.settings, "media_dir", tmp_path / "media")
    (tmp_path / "media").mkdir()
    return tmp_path / "media"


@pytest.fixture
def clean_db(db):
    from sqlalchemy import delete

    for table in (
        models.PlexItem,
        models.Job,
        models.Video,
        models.Channel,
        models.PlexServer,
        models.Setting,
    ):
        db.execute(delete(table))
    db.commit()
    yield db
