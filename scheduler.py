"""Chequea todos los competidores de todos los usuarios cada N horas."""

import logging
from datetime import datetime

from apscheduler.schedulers.background import BackgroundScheduler

from scraper import fetch_value
from alerts import send_price_change_alert
from db import get_connection

log = logging.getLogger(__name__)

CHECK_INTERVAL_HOURS = 6
# Solo los planes pagos reciben alertas por email (feature del plan Pro/Business).
PLANS_WITH_ALERTS = ("pro", "business")


def check_all_competitors():
    db = get_connection()
    try:
        rows = db.execute(
            """
            SELECT competitors.*, users.email AS user_email, users.plan AS user_plan
            FROM competitors
            JOIN users ON users.id = competitors.user_id
            """
        ).fetchall()
        log.info(f"[scheduler] chequeando {len(rows)} competidor(es)...")
        for c in rows:
            new_value = fetch_value(c["url"], c["selector"])
            last = db.execute(
                "SELECT value FROM snapshots WHERE competitor_id = ? ORDER BY checked_at DESC LIMIT 1",
                (c["id"],),
            ).fetchone()
            old_value = last["value"] if last else None

            db.execute(
                "INSERT INTO snapshots (competitor_id, value, checked_at) VALUES (?, ?, ?)",
                (c["id"], new_value, datetime.now().isoformat()),
            )
            db.commit()

            if (
                old_value is not None
                and new_value is not None
                and new_value != old_value
                and c["user_plan"] in PLANS_WITH_ALERTS
            ):
                send_price_change_alert(
                    to_email=c["user_email"],
                    competitor_name=c["name"],
                    url=c["url"],
                    old_value=old_value,
                    new_value=new_value,
                )
    finally:
        db.close()


def start_scheduler():
    scheduler = BackgroundScheduler()
    scheduler.add_job(check_all_competitors, "interval", hours=CHECK_INTERVAL_HOURS)
    scheduler.start()
    return scheduler
