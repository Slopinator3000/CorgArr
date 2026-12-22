from datetime import datetime, timedelta

from apscheduler.schedulers.background import BackgroundScheduler

from . import tasks


def start() -> BackgroundScheduler:
    scheduler = BackgroundScheduler(job_defaults={"coalesce": True, "max_instances": 1})
    soon = datetime.now() + timedelta(minutes=3)  # let Suwayomi and the first sync settle
    scheduler.add_job(tasks.sync_downloads, "interval", seconds=15, id="sync")
    scheduler.add_job(tasks.search_wanted, "interval", minutes=15, id="search")
    scheduler.add_job(tasks.check_suwayomi, "interval", minutes=5, id="suwayomi")
    scheduler.add_job(tasks.refresh_due, "interval", hours=1, id="refresh", next_run_time=soon)
    scheduler.add_job(tasks.scan_library, "interval", hours=24, id="scan",
                      next_run_time=soon + timedelta(minutes=10))  # also for a server that restarts every night
    scheduler.start()
    return scheduler
