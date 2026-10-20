from __future__ import annotations

import os

from fastapi import APIRouter, Depends, Response
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.orm import Session

from ..db.base import get_db
from ..runtime import rt
from ..services import metrics

router = APIRouter()


@router.get("/healthz")
def healthz(db: Session = Depends(get_db)):
    problems = []
    try:
        db.execute(text("SELECT 1"))
    except Exception as exc:
        problems.append(f"database: {exc}")
    if not rt.media_dir.is_dir() or not os.access(rt.media_dir, os.W_OK):
        problems.append("media directory not writable")
    if rt.worker is None or rt.worker._task is None or rt.worker._task.done():
        problems.append("worker not running")
    status = 503 if problems else 200
    return JSONResponse(
        {"status": "ok" if not problems else "error", "problems": problems}, status_code=status
    )


@router.get("/metrics")
def prom_metrics(db: Session = Depends(get_db)):
    metrics.refresh_gauges(db)
    return Response(metrics.render(), media_type="text/plain; version=0.0.4; charset=utf-8")
