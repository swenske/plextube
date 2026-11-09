"""FastAPI application and process entry point."""

from __future__ import annotations

import json
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import unquote

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select

from . import __version__
from .db.base import init_engine, session_scope
from .db.models import User
from .logging_setup import setup_logging
from .runtime import rt
from .scheduler import Scheduler
from .security import hash_password
from .services import library, metrics
from .web.common import FLASH_COOKIE, STATIC_DIR
from .worker import Worker

log = logging.getLogger("plextube")

PUBLIC_PATHS = ("/login", "/healthz", "/metrics", "/static/")


def run_migrations() -> None:
    from alembic import command
    from alembic.config import Config

    ini = Path(__file__).parent / "db" / "alembic.ini"
    cfg = Config(str(ini)) if ini.exists() else Config()
    cfg.set_main_option("skip_logging", "1")
    cfg.set_main_option("script_location", str(Path(__file__).parent / "db" / "migrations"))
    cfg.set_main_option("sqlalchemy.url", rt.settings.database_url.replace("%", "%%"))
    logging.getLogger("alembic").setLevel(logging.WARNING)
    command.upgrade(cfg, "head")
    log.info("database schema up to date")


def bootstrap_admin() -> None:
    with session_scope() as s:
        existing = s.execute(select(User)).scalars().first()
        if existing:
            return
        password = rt.settings.admin_password
        if not password:
            import secrets

            password = secrets.token_urlsafe(12)
            log.warning(
                "no PLEXTUBE_ADMIN_PASSWORD set: generated password for '%s': %s",
                rt.settings.admin_user,
                password,
            )
        s.add(User(username=rt.settings.admin_user, password_hash=hash_password(password)))
        log.info("created admin user '%s'", rt.settings.admin_user)


@asynccontextmanager
async def lifespan(app: FastAPI):
    rt.media_dir.mkdir(parents=True, exist_ok=True)
    rt.incoming_dir.mkdir(parents=True, exist_ok=True)
    if stale := library.clean_incoming_root(rt.incoming_dir):
        log.info("removed %d unfinished download folder(s) from %s", stale, rt.incoming_dir)
    from .services.youtube import YoutubeService

    metrics.INFO.info({"version": __version__, "ytdlp_version": YoutubeService.version()})
    rt.worker = Worker()
    rt.worker.start()
    rt.scheduler = Scheduler()
    rt.scheduler.start()
    log.info(
        "plextube %s started (yt-dlp %s), media in %s, downloads in %s",
        __version__,
        YoutubeService.version(),
        rt.media_dir,
        rt.incoming_dir,
    )
    try:
        yield
    finally:
        rt.scheduler.stop()
        await rt.worker.stop()


def create_app() -> FastAPI:
    init_engine(rt.settings.database_url)
    app = FastAPI(title="plextube", version=__version__, lifespan=lifespan, docs_url=None, redoc_url=None)
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    from .web import activity, auth, channels, dashboard, settings, system, videos

    for module in (auth, dashboard, channels, videos, settings, activity, system):
        app.include_router(module.router)

    @app.middleware("http")
    async def auth_and_flash(request: Request, call_next):
        path = request.url.path
        request.state.user = None
        request.state.flash = None
        raw = request.cookies.get(FLASH_COOKIE)
        if raw:
            try:
                request.state.flash = json.loads(unquote(raw))
            except ValueError:
                pass
        uid = rt.crypto.read_session(request.cookies.get("pt_session"))
        if uid is not None:
            with session_scope() as s:
                user = s.get(User, uid)
                request.state.user = {"id": user.id, "username": user.username} if user else None
        if request.state.user is None and not path.startswith(PUBLIC_PATHS):
            if request.headers.get("HX-Request") == "true":
                resp = Response(status_code=401)
                resp.headers["HX-Redirect"] = "/login"
                return resp
            return RedirectResponse(f"/login?next={path}", status_code=303)
        response = await call_next(request)
        if raw:
            response.delete_cookie(FLASH_COOKIE)
        return response

    return app


def run() -> None:
    setup_logging(rt.settings.log_json, rt.settings.log_level)
    init_engine(rt.settings.database_url)
    run_migrations()
    bootstrap_admin()
    uvicorn.run(
        "plextube.main:create_app",
        factory=True,
        host=rt.settings.host,
        port=rt.settings.port,
        log_config=None,
        access_log=False,
        proxy_headers=True,
        forwarded_allow_ips="*",
    )


if __name__ == "__main__":
    run()
