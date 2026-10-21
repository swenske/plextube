"""Periodic triggers: channel checks and retention."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger
from sqlalchemy import select

from .db.base import session_scope
from .db.models import Channel
from .runtime import rt
from .services.jobs import enqueue_check, enqueue_retention
from .services.update import run_update_check
from .settings_store import AppSettings, load_settings

log = logging.getLogger("plextube.scheduler")


def enqueue_all_checks() -> int:
    with session_scope() as s:
        channels = s.execute(select(Channel).where(Channel.enabled.is_(True))).scalars().all()
        n = 0
        for c in channels:
            if enqueue_check(s, c):
                n += 1
    log.info("scheduled check of %d channel(s)", n)
    return n


def enqueue_retention_job() -> None:
    with session_scope() as s:
        enqueue_retention(s)


class Scheduler:
    def __init__(self) -> None:
        self._sched = BackgroundScheduler(job_defaults={"coalesce": True, "max_instances": 1})

    def start(self) -> None:
        with session_scope() as s:
            app = load_settings(s)
        self.apply(app, first_run_delay=90)
        self._sched.start()

    def stop(self) -> None:
        self._sched.shutdown(wait=False)

    def apply(self, app: AppSettings, first_run_delay: int | None = None) -> None:
        minutes = max(5, int(app.check_interval_minutes or 60))
        next_run = datetime.now() + timedelta(seconds=first_run_delay) if first_run_delay else None
        self._sched.add_job(
            enqueue_all_checks,
            IntervalTrigger(minutes=minutes),
            id="checks",
            replace_existing=True,
            next_run_time=next_run or datetime.now() + timedelta(minutes=minutes),
        )
        hour = min(23, max(0, int(app.retention_hour)))
        self._sched.add_job(
            enqueue_retention_job, CronTrigger(hour=hour, minute=15), id="retention", replace_existing=True
        )
        if rt.settings.update_check:
            self._sched.add_job(
                run_update_check,
                IntervalTrigger(hours=6),
                id="update_check",
                replace_existing=True,
                next_run_time=datetime.now() + timedelta(seconds=120),
            )
        log.info("checks every %d min, retention daily at %02d:15", minutes, hour)

    def next_check(self) -> datetime | None:
        job = self._sched.get_job("checks")
        return job.next_run_time.replace(tzinfo=None) if job and job.next_run_time else None
