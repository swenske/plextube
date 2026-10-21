"""Asyncio job runner: claims queued jobs from the database and runs handlers in threads."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from datetime import datetime

from sqlalchemy import or_, select

from .db.base import session_scope
from .db.models import Job, JobStatus, Video, VideoStatus
from .services.jobs import DOWNLOAD_TYPES, HANDLERS, JobContext
from .settings_store import load_settings

log = logging.getLogger("plextube.worker")

OTHER_CONCURRENCY = 2


class Worker:
    def __init__(self) -> None:
        self._stop = asyncio.Event()
        self._tasks: dict[int, tuple[str, asyncio.Task]] = {}
        self._task: asyncio.Task | None = None

    # ----- lifecycle -----------------------------------------------------------------------------
    def start(self) -> None:
        self.recover()
        self._task = asyncio.create_task(self._loop(), name="plextube-worker")

    async def stop(self, timeout: float = 30.0) -> None:
        self._stop.set()
        if self._task:
            await self._task
        pending = [t for _, t in self._tasks.values()]
        if pending:
            log.info("waiting for %d running job(s)", len(pending))
            await asyncio.wait(pending, timeout=timeout)

    @staticmethod
    def recover() -> None:
        """Re-queue jobs/videos left 'running' by a previous process."""
        with session_scope() as s:
            stuck = s.execute(select(Job).where(Job.status == JobStatus.RUNNING)).scalars().all()
            for job in stuck:
                job.status = JobStatus.QUEUED
                job.started_at = None
            for video in s.execute(select(Video).where(Video.status == VideoStatus.DOWNLOADING)).scalars():
                video.status = VideoStatus.QUEUED
            if stuck:
                log.info("re-queued %d interrupted job(s)", len(stuck))

    # ----- loop ----------------------------------------------------------------------------------
    async def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self._claim()
            except Exception:
                log.exception("worker tick failed")
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=2.0)
            except TimeoutError:
                pass

    def _counts(self) -> tuple[int, int]:
        downloads = sum(1 for t, _ in self._tasks.values() if t in DOWNLOAD_TYPES)
        return downloads, len(self._tasks) - downloads

    def _claim(self) -> None:
        with session_scope() as s:
            app = load_settings(s)
            downloads, others = self._counts()
            now = datetime.now()
            candidates = (
                s.execute(
                    select(Job)
                    .where(Job.status == JobStatus.QUEUED, or_(Job.run_after.is_(None), Job.run_after <= now))
                    .order_by(Job.priority, Job.id)
                    .limit(50)
                )
                .scalars()
                .all()
            )
            running_keys = {
                k
                for (k,) in s.execute(
                    select(Job.dedupe_key).where(Job.status == JobStatus.RUNNING, Job.dedupe_key.is_not(None))
                )
            }
            for job in candidates:
                # Never run two jobs with the same key at once (e.g. the backfill check of a new
                # channel and a manual "Check now"): the second one would re-insert the same videos.
                if job.dedupe_key and job.dedupe_key in running_keys:
                    continue
                is_download = job.type in DOWNLOAD_TYPES
                if is_download and downloads >= app.download_concurrency:
                    continue
                if not is_download and others >= OTHER_CONCURRENCY:
                    continue
                if job.type not in HANDLERS:
                    job.status = JobStatus.FAILED
                    job.error = f"unknown job type {job.type}"
                    continue
                job.status = JobStatus.RUNNING
                job.started_at = now
                s.flush()
                task = asyncio.create_task(asyncio.to_thread(self._run, job.id, job.type, job.payload))
                self._tasks[job.id] = (job.type, task)
                task.add_done_callback(lambda _t, jid=job.id: self._tasks.pop(jid, None))
                if job.dedupe_key:
                    running_keys.add(job.dedupe_key)
                if is_download:
                    downloads += 1
                else:
                    others += 1

    # ----- execution -----------------------------------------------------------------------------
    @staticmethod
    def _run(job_id: int, job_type: str, payload_json: str) -> None:
        ctx = JobContext(job_id, job_type)
        started = time.monotonic()
        try:
            payload = json.loads(payload_json or "{}")
        except ValueError:
            payload = {}
        status, error = JobStatus.DONE, None
        try:
            HANDLERS[job_type](ctx, payload)
        except Exception as exc:  # the handler already logged details
            status, error = JobStatus.FAILED, str(exc)[:2000]
            ctx.logger.warning("job failed: %s", exc)
        duration = time.monotonic() - started
        with session_scope() as s:
            job = s.get(Job, job_id)
            if job is not None:
                job.status = status
                job.error = error
                job.finished_at = datetime.now()
                job.duration = duration
                job.log = ctx.text

    @property
    def running(self) -> list[int]:
        return list(self._tasks)
