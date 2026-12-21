from apscheduler.schedulers.background import BackgroundScheduler

from . import tasks


def start() -> BackgroundScheduler:
    scheduler = BackgroundScheduler(job_defaults={"coalesce": True, "max_instances": 1})
    scheduler.add_job(tasks.sync_downloads, "interval", seconds=15, id="sync")
    scheduler.add_job(tasks.search_wanted, "interval", minutes=15, id="search")
    scheduler.start()
    return scheduler
