"""
scheduler.py — Background Job Scheduler for Annapurna AI
==========================================================
Runs alongside Flask (non-blocking background thread).
Triggers SMS weather alerts and morning summaries automatically.

Usage — import and call start_scheduler() once in your app entry point:

    # In server.py (or app.py / __init__.py):
    from scheduler import start_scheduler
    start_scheduler()

Install dependency:
    pip install apscheduler
"""

try:
    from apscheduler.schedulers.background import BackgroundScheduler
    from apscheduler.triggers.cron import CronTrigger
    from apscheduler.triggers.interval import IntervalTrigger
except ImportError:
    BackgroundScheduler = CronTrigger = IntervalTrigger = None
import atexit

_scheduler = None   # singleton — prevent double-start on Flask debug reload


def start_scheduler():
    global _scheduler
    if BackgroundScheduler is None:
        print("[Scheduler] APScheduler is not installed; scheduled alerts are disabled.")
        return None
    if _scheduler and _scheduler.running:
        print("[Scheduler] Already running — skipping duplicate start")
        return _scheduler

    # Import here to avoid circular imports at module load
    from .sms_alerts import run_alert_checks, run_morning_summary

    _scheduler = BackgroundScheduler(timezone="Asia/Kolkata")

    # ── Daily morning summary — every day at 7:00 AM IST ──────────────────────
    _scheduler.add_job(
        func     = run_morning_summary,
        trigger  = CronTrigger(hour=7, minute=0, timezone="Asia/Kolkata"),
        id       = "morning_summary",
        name     = "Daily 7AM farm weather summary",
        replace_existing = True,
    )

    # ── Alert checks — every 6 hours (8 AM, 2 PM, 8 PM, 2 AM) ───────────────
    _scheduler.add_job(
        func     = run_alert_checks,
        trigger  = IntervalTrigger(hours=6),
        id       = "alert_checks",
        name     = "6-hourly weather alert check",
        replace_existing = True,
    )

    _scheduler.start()
    print("[Scheduler] Started: daily 7 AM summary and six-hour alert checks")

    # Graceful shutdown when Flask exits
    atexit.register(lambda: _scheduler.shutdown(wait=False))

    return _scheduler
