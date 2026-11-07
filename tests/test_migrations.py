from pathlib import Path

import sqlalchemy as sa
from alembic import command
from alembic.config import Config

import plextube


def _config(url: str) -> Config:
    cfg = Config()
    cfg.set_main_option("skip_logging", "1")
    cfg.set_main_option("script_location", str(Path(plextube.__file__).parent / "db" / "migrations"))
    cfg.set_main_option("sqlalchemy.url", url)
    return cfg


def test_throttling_defaults_moved_unless_changed(tmp_path):
    url = f"sqlite:///{tmp_path / 'plextube.db'}"
    cfg = _config(url)
    command.upgrade(cfg, "74ba5cf886da")
    engine = sa.create_engine(url)
    with engine.begin() as conn:
        conn.execute(
            sa.text("INSERT INTO setting (key, value) VALUES (:k, :v)"),
            [
                {"k": "sleep_requests", "v": "1.0"},  # old default: moved
                {"k": "sleep_interval", "v": "5"},  # changed by the user: kept
                {"k": "max_sleep_interval", "v": "6"},  # old default: moved
                {"k": "check_limit", "v": "30"},  # not throttling: untouched
            ],
        )
    command.upgrade(cfg, "head")
    with engine.connect() as conn:
        stored = dict(conn.execute(sa.text("SELECT key, value FROM setting")).all())
    engine.dispose()
    assert stored == {
        "sleep_requests": "3.0",
        "sleep_interval": "5",
        "max_sleep_interval": "20",
        "check_limit": "30",
    }


def test_play_app_links_without_app_on_computers_and_android(tmp_path):
    for old, new in (('"all"', '"ios"'), ('"mobile"', '"ios"'), ('"web"', '"web"')):
        url = f"sqlite:///{tmp_path / (old.strip(chr(34)) + '.db')}"
        cfg = _config(url)
        command.upgrade(cfg, "9a7a02b7a0b4")
        engine = sa.create_engine(url)
        with engine.begin() as conn:
            conn.execute(
                sa.text("INSERT INTO setting (key, value) VALUES ('play_app_links', :v)"), {"v": old}
            )
        command.upgrade(cfg, "head")
        with engine.connect() as conn:
            stored = conn.execute(sa.text("SELECT value FROM setting WHERE key = 'play_app_links'")).scalar()
        engine.dispose()
        assert stored == new, old
