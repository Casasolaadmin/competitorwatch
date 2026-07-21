"""
Registro de consumo y validación de límites por plan.

Todo lo que "cuesta" (un análisis/scrape, un PDF) pasa por acá:
  - se registra en usage_events (para costos y métricas),
  - se valida contra los límites del plan del usuario ANTES de ejecutarse.

Los límites se leen siempre de config.PLANS (fuente única), nunca hardcodeados.
"""

from datetime import datetime

import config


# ---------- Registro de consumo ----------

def record_usage(
    db,
    user_id: int,
    event_type: str,
    pages_processed: int = 0,
    duration_ms: int = 0,
    had_error: bool = False,
    estimated_cost_usd: float = 0.0,
):
    """Inserta un evento de consumo. event_type: 'analysis' | 'auto_update' | 'pdf_report'."""
    db.execute(
        "INSERT INTO usage_events "
        "(user_id, event_type, pages_processed, duration_ms, had_error, estimated_cost_usd, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            user_id,
            event_type,
            pages_processed,
            duration_ms,
            1 if had_error else 0,
            estimated_cost_usd,
            datetime.now().isoformat(),
        ),
    )
    db.commit()


# ---------- Conteos ----------

def competitor_count(db, user_id: int) -> int:
    return db.execute(
        "SELECT COUNT(*) AS c FROM competitors WHERE user_id = ?", (user_id,)
    ).fetchone()["c"]


def product_count(db, user_id: int) -> int:
    return db.execute(
        "SELECT COUNT(*) AS c FROM products WHERE user_id = ?", (user_id,)
    ).fetchone()["c"]


def analyses_used(db, user_id: int) -> int:
    """Scrapeos manuales consumidos en el mes calendario en curso (el cupo se
    renueva el día 1 de cada mes). created_at es TEXT ISO, así que comparar
    contra 'YYYY-MM-01' funciona por orden lexicográfico tanto en SQLite como
    en Postgres."""
    month_start = datetime.now().strftime("%Y-%m-01")
    return db.execute(
        "SELECT COALESCE(SUM(pages_processed), 0) AS c FROM usage_events "
        "WHERE user_id = ? AND event_type = 'analysis' AND created_at >= ?",
        (user_id, month_start),
    ).fetchone()["c"]


def pdf_reports_this_month(db, user_id: int) -> int:
    prefix = datetime.now().strftime("%Y-%m")  # 'YYYY-MM', created_at es ISO
    return db.execute(
        "SELECT COUNT(*) AS c FROM usage_events "
        "WHERE user_id = ? AND event_type = 'pdf_report' AND created_at LIKE ?",
        (user_id, prefix + "%"),
    ).fetchone()["c"]


# ---------- Validaciones (backend) ----------
# Cada una devuelve (permitido: bool, motivo: str). El motivo se muestra al usuario.

def can_add_competitor(db, user) -> tuple[bool, str]:
    plan = config.get_plan(user["plan"])
    if competitor_count(db, user["id"]) >= plan["max_competitors"]:
        return False, (
            f"Tu plan {plan['name']} permite hasta {plan['max_competitors']} "
            f"competidor(es). Mejorá tu plan para agregar más."
        )
    return True, ""


def can_add_product(db, user) -> tuple[bool, str]:
    plan = config.get_plan(user["plan"])
    if product_count(db, user["id"]) >= plan["max_products"]:
        return False, (
            f"Tu plan {plan['name']} permite hasta {plan['max_products']} "
            f"producto(s) monitoreado(s). Mejorá tu plan para agregar más."
        )
    return True, ""


def can_analyze(db, user, pages_requested: int = 1) -> tuple[bool, str]:
    """Valida el tope de scrapeos manuales del mes calendario en curso."""
    plan = config.get_plan(user["plan"])
    cap = plan["max_analyses_per_month"]
    if cap is not None and analyses_used(db, user["id"]) + pages_requested > cap:
        return False, (
            f"Tu plan {plan['name']} permite hasta {cap} scrapeos manuales por mes. "
            f"Mejorá tu plan o esperá a que se renueve el cupo el próximo mes."
        )
    return True, ""


def scrapes_left(db, user) -> int | None:
    plan = config.get_plan(user["plan"])
    cap = plan["max_analyses_per_month"]
    if cap is None:
        return None
    return max(0, cap - analyses_used(db, user["id"]))


def can_generate_pdf(db, user) -> tuple[bool, str]:
    plan = config.get_plan(user["plan"])
    cap = plan["monthly_pdf"]
    if cap == 0:
        return False, f"Tu plan {plan['name']} no incluye reportes PDF."
    if pdf_reports_this_month(db, user["id"]) >= cap:
        return False, f"Llegaste a los {cap} reportes PDF de este mes."
    return True, ""


# ---------- Resumen para el dashboard ----------

def usage_summary(db, user) -> dict:
    plan = config.get_plan(user["plan"])
    used_analyses = analyses_used(db, user["id"])
    cap = plan["max_analyses_per_month"]
    return {
        "plan_key": user["plan"],
        "plan_name": plan["name"],
        "competitors": competitor_count(db, user["id"]),
        "max_competitors": plan["max_competitors"],
        "products": product_count(db, user["id"]),
        "max_products": plan["max_products"],
        "analyses_used": used_analyses,
        "max_analyses": cap,
        "analyses_left": None if cap is None else max(0, cap - used_analyses),
        "pdf_used": pdf_reports_this_month(db, user["id"]),
        "max_pdf": plan["monthly_pdf"],
        "daily_auto_update": plan["daily_auto_update"],
    }
