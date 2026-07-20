"""Chequea todos los competidores de todos los usuarios cada N horas."""

import sqlite3
import logging
from datetime import datetime

from apscheduler.schedulers.background import BackgroundScheduler

from scraper import fetch_value

log = logging.getLogger(__name__)

DB_PATH = "app.db"
CHECK_INTERVAL_HOURS = 6


def check_all_competitors():
    db = sqlite3.connect(DB_PATH)
    db.row_factory = sqlite3.Row
    try:
        competitors = db.execute("SELECT * FROM competitors").fetchall()
        log.info(f"[scheduler] chequeando {len(competitors)} competidor(es)...")
        for c in competitors:
            value = fetch_value(c["url"], c["selector"])
            db.execute(
                "INSERT INTO snapshots (competitor_id, value, checked_at) VALUES (?, ?, ?)",
                (c["id"], value, datetime.now().isoformat()),
            )
        db.commit()
    finally:
        db.close()


def start_scheduler():
    scheduler = BackgroundScheduler()
    scheduler.add_job(check_all_competitors, "interval", hours=CHECK_INTERVAL_HOURS)
    scheduler.start()
    return scheduler
