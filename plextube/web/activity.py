from __future__ import annotations

from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, Request
from sqlalchemy import delete as sa_delete
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db.base import get_db
from ..db.models import Job, JobStatus, Video, VideoStatus
from ..services.jobs import enqueue_posters, enqueue_retention
from .common import hx_redirect, redirect, render

router = APIRouter()


SORT_COLUMNS = {
    "id": Job.id,
    "type": Job.type,
    "status": Job.status,
    "created": Job.created_at,
    "duration": Job.duration,
}


@router.get("/activity")
def activity(
    request: Request, status: str = "", sort: str = "id", dir: str = "desc", db: Session = Depends(get_db)
):
    q = select(Job)
    if status:
        q = q.where(Job.status == status)
    sort = sort if sort in SORT_COLUMNS else "id"
    dir = "asc" if dir == "asc" else "desc"
    column = SORT_COLUMNS[sort]
    order = column.asc() if dir == "asc" else column.desc()
    jobs = db.execute(q.order_by(order, Job.id.desc()).limit(200)).scalars().all()
    return render(request, "activity.html", jobs=jobs, status=status, sort=sort, dir=dir)


@router.get("/jobs/{job_id}")
def job_detail(request: Request, job_id: int, db: Session = Depends(get_db)):
    job = db.get(Job, job_id)
    if job is None:
        return redirect("/activity", "Job not found.", "error")
    return render(request, "job_detail.html", job=job)


@router.post("/jobs/{job_id}/cancel")
def cancel(job_id: int, db: Session = Depends(get_db)):
    job = db.get(Job, job_id)
    if job and job.status == JobStatus.QUEUED:
        job.status = JobStatus.CANCELLED
        job.finished_at = datetime.now()
        if job.type == "download":
            import json

            vid = json.loads(job.payload or "{}").get("video_id")
            v = db.get(Video, vid) if vid else None
            if v and v.status == VideoStatus.QUEUED:
                v.status = VideoStatus.NEW
        db.commit()
        return hx_redirect("/activity", "Job cancelled.")
    return hx_redirect("/activity", "Only queued jobs can be cancelled.", "warning")


@router.post("/jobs/clear")
def clear(db: Session = Depends(get_db)):
    cutoff = datetime.now() - timedelta(hours=1)
    db.execute(
        sa_delete(Job).where(
            Job.status.in_([JobStatus.DONE, JobStatus.FAILED, JobStatus.CANCELLED]), Job.finished_at < cutoff
        )
    )
    db.commit()
    return hx_redirect("/activity", "Finished jobs older than an hour cleared.")


@router.post("/jobs/retention")
def run_retention(db: Session = Depends(get_db)):
    enqueue_retention(db)
    db.commit()
    return hx_redirect("/activity", "Retention queued.")


@router.post("/jobs/posters")
def run_posters(db: Session = Depends(get_db)):
    enqueue_posters(db)
    db.commit()
    return hx_redirect("/activity", "Poster refresh queued.")
