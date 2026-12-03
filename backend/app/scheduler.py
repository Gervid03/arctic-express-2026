"""APScheduler in the same process. The jobs themselves are rows in `jobs`, so they survive a restart."""
from __future__ import annotations

import traceback

from apscheduler.schedulers.background import BackgroundScheduler

from . import tracking

_sched: BackgroundScheduler | None = None


def tick() -> None:
    for job in tracking.due_jobs():
        tracking.mark_ran(job)  # first, so a failing job doesn't spin
        try:
            tracking.run_job(job)
        except Exception:
            traceback.print_exc()


def start() -> None:
    global _sched
    if _sched:
        return
    _sched = BackgroundScheduler(timezone="UTC")
    _sched.add_job(tick, "interval", minutes=1, id="tick", max_instances=1, coalesce=True)
    _sched.start()


def stop() -> None:
    global _sched
    if _sched:
        _sched.shutdown(wait=False)
        _sched = None
