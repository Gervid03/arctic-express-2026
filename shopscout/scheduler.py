"""Background jobs (the 'night shift'): keep projects fresh and record our own price history.

Started by server.py when SCHEDULER=1. Intervals are configurable via env.
Wallet jobs (post debits to Creem, daily copy of the ledger) start whenever WALLETS=1.
"""
import os

from apscheduler.schedulers.background import BackgroundScheduler

import services
import wallets

TZ = os.getenv("TZ_NAME", "Europe/Helsinki")


def start() -> BackgroundScheduler:
    s = BackgroundScheduler(timezone=TZ)
    s.add_job(services.refresh_all_projects, "interval",
              hours=float(os.getenv("PROJECT_REFRESH_HOURS", "6")), id="refresh_projects",
              max_instances=1, coalesce=True)
    s.add_job(services.snapshot_tracked_prices, "interval",
              hours=float(os.getenv("PRICE_SNAPSHOT_HOURS", "1")), id="snapshot_prices",
              max_instances=1, coalesce=True)
    s.add_job(services.poll_trackers, "interval",
              minutes=float(os.getenv("TRACKER_POLL_MINUTES", "5")), id="poll_trackers",
              max_instances=1, coalesce=True)
    s.start()
    print("[scheduler] started:", [j.id for j in s.get_jobs()])
    return s


def start_wallets() -> BackgroundScheduler | None:
    if not wallets.enabled():
        print(f"[wallets] {wallets.mode()}")
        return None
    s = BackgroundScheduler(timezone=TZ)
    s.add_job(wallets.flush, "interval", seconds=int(os.getenv("WALLET_FLUSH_SECONDS", "30")),
              id="wallet_flush", max_instances=1, coalesce=True)
    s.add_job(wallets.sync, "cron", hour=int(os.getenv("WALLET_SYNC_HOUR", "3")),
              id="wallet_sync", max_instances=1, coalesce=True)
    s.start()
    print(f"[wallets] {wallets.mode()} mode:", [j.id for j in s.get_jobs()])
    return s
