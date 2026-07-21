"""Actualización automática diaria de productos, solo para planes que la incluyen."""

import logging
import time
from datetime import datetime

from apscheduler.schedulers.background import BackgroundScheduler

import config
import plan_limits
from scraper import fetch_value
from alerts import send_price_change_alert
from db import get_connection

log = logging.getLogger(__name__)

# Una corrida por día (a esta hora, hora del server).
DAILY_RUN_HOUR = 6


def _plans_with_auto_update():
    return [k for k, v in config.PLANS.items() if v["daily_auto_update"]]


def run_daily_updates():
    """Analiza los productos de los usuarios cuyo plan incluye auto-update diario.
    Guarda snapshot, registra consumo y manda alerta por email si cambió el valor."""
    db = get_connection()
    try:
        eligible_plans = _plans_with_auto_update()
        if not eligible_plans:
            return
        placeholders = ",".join("?" for _ in eligible_plans)
        rows = db.execute(
            f"""
            SELECT products.*, users.email AS user_email, users.plan AS user_plan
            FROM products
            JOIN users ON users.id = products.user_id
            WHERE users.plan IN ({placeholders})
            """,
            tuple(eligible_plans),
        ).fetchall()
        log.info(f"[scheduler] auto-update diario: {len(rows)} producto(s)")

        for p in rows:
            started = time.monotonic()
            new_value = fetch_value(p["url"], p["selector"])
            duration_ms = int((time.monotonic() - started) * 1000)

            last = db.execute(
                "SELECT value FROM snapshots WHERE product_id = ? ORDER BY checked_at DESC LIMIT 1",
                (p["id"],),
            ).fetchone()
            old_value = last["value"] if last else None

            db.execute(
                "INSERT INTO snapshots (product_id, value, checked_at) VALUES (?, ?, ?)",
                (p["id"], new_value, datetime.now().isoformat()),
            )
            db.commit()

            plan_limits.record_usage(
                db,
                user_id=p["user_id"],
                event_type="auto_update",
                pages_processed=1,
                duration_ms=duration_ms,
                had_error=(new_value is None),
                estimated_cost_usd=config.COST_PER_ANALYSIS_USD,
            )

            if old_value is not None and new_value is not None and new_value != old_value:
                send_price_change_alert(
                    to_email=p["user_email"],
                    competitor_name=p["name"],
                    url=p["url"],
                    old_value=old_value,
                    new_value=new_value,
                )
    finally:
        db.close()


def start_scheduler():
    scheduler = BackgroundScheduler()
    scheduler.add_job(run_daily_updates, "cron", hour=DAILY_RUN_HOUR)
    scheduler.start()
    return scheduler
