"""
CompetitorWatch - SaaS
----------------------
App web multi-usuario. Cada usuario registra competidores (negocios) y sus
productos (páginas), el sistema los analiza y guarda el historial de precios.
Planes con suscripción vía Mercado Pago; límites por plan validados en backend.
"""

import csv
import io
import logging
import os
import time
import json
from datetime import datetime
from urllib.parse import urlparse

from flask import Flask, Response, render_template, request, redirect, url_for, session, flash
from flask_wtf import CSRFProtect
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from werkzeug.security import generate_password_hash, check_password_hash

import config
import plan_limits
import billing
from accounts import normalize_email
from discovery import discover_company
from scraper import fetch_value
from scheduler import start_scheduler
from db import get_db, close_db, init_db

log = logging.getLogger(__name__)

app = Flask(__name__)
app.secret_key = config.SECRET_KEY
app.teardown_appcontext(close_db)

# Cookie de sesión endurecida (hallazgo de auditoría). HttpOnly y SameSite=Lax
# siempre; Secure solo en producción (DATABASE_URL presente = Postgres/Railway),
# porque en dev local se sirve por http:// y el navegador descartaría la cookie.
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_SECURE"] = bool(config.DATABASE_URL)


def _is_http_url(url: str) -> bool:
    """Valida que la URL sea http/https antes de guardarla. No reemplaza el
    guard anti-SSRF del scraper (que corre en el momento del análisis) — esto
    solo evita guardar esquemas raros (javascript:, data:, etc) que quedarían
    como link clickeable en el propio dashboard del usuario."""
    try:
        return urlparse(url).scheme in ("http", "https")
    except ValueError:
        return False

csrf = CSRFProtect(app)
limiter = Limiter(get_remote_address, app=app, storage_uri="memory://")


def current_user():
    uid = session.get("user_id")
    if not uid:
        return None
    db = get_db()
    return db.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()


def _run_analysis(db, user_id, product):
    """Ejecuta un análisis (scrape) de un producto, guarda el snapshot y
    registra el consumo. Devuelve el valor obtenido (o None)."""
    started = time.monotonic()
    value = fetch_value(product["url"], product["selector"])
    duration_ms = int((time.monotonic() - started) * 1000)
    db.execute(
        "INSERT INTO snapshots (product_id, value, checked_at) VALUES (?, ?, ?)",
        (product["id"], value, datetime.now().isoformat()),
    )
    db.commit()
    plan_limits.record_usage(
        db,
        user_id=user_id,
        event_type="analysis",
        pages_processed=1,
        duration_ms=duration_ms,
        had_error=(value is None),
        estimated_cost_usd=config.COST_PER_ANALYSIS_USD,
    )
    return value


def _company_name_from_url(url: str) -> str:
    host = urlparse(url).netloc.replace("www.", "")
    return host.split(":")[0] or "Competidor"


@app.route("/")
def home():
    return render_template(
        "landing.html",
        user=current_user(),
        plans=config.PLANS,
    )


@app.route("/signup", methods=["GET", "POST"])
@limiter.limit("5 per hour", methods=["POST"])
def signup():
    if request.method == "POST":
        email = request.form["email"].strip().lower()
        password = request.form["password"]
        db = get_db()

        if "@" not in email or "." not in email.rsplit("@", 1)[-1]:
            flash("Ingresá un email válido.")
            return redirect(url_for("signup"))
        if len(password) < 8:
            flash("La contraseña tiene que tener al menos 8 caracteres.")
            return redirect(url_for("signup"))

        # Unicidad por email exacto...
        if db.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone():
            flash("Ese email ya está registrado.")
            return redirect(url_for("signup"))

        # ...y anti-abuso por email normalizado (evita gmail +tag / puntos).
        normalized = normalize_email(email)
        if db.execute(
            "SELECT id FROM users WHERE email_normalized = ?", (normalized,)
        ).fetchone():
            flash("Ya existe una cuenta asociada a ese email.")
            return redirect(url_for("signup"))

        db.execute(
            "INSERT INTO users (email, email_normalized, password_hash, plan, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (
                email,
                normalized,
                generate_password_hash(password),
                config.DEFAULT_PLAN,
                datetime.now().isoformat(),
            ),
        )
        db.commit()
        user = db.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
        session["user_id"] = user["id"]
        return redirect(url_for("dashboard"))
    return render_template("signup.html")


@app.route("/login", methods=["GET", "POST"])
@limiter.limit("10 per minute", methods=["POST"])
def login():
    if request.method == "POST":
        email = request.form["email"].strip().lower()
        password = request.form["password"]
        db = get_db()
        user = db.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
        if user is None or not check_password_hash(user["password_hash"], password):
            flash("Email o contraseña incorrectos.")
            return redirect(url_for("login"))
        session["user_id"] = user["id"]
        return redirect(url_for("dashboard"))
    return render_template("login.html")


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("home"))


@app.route("/dashboard")
def dashboard():
    user = current_user()
    if not user:
        return redirect(url_for("login"))
    db = get_db()
    competitors = db.execute(
        "SELECT * FROM competitors WHERE user_id = ? ORDER BY created_at DESC",
        (user["id"],),
    ).fetchall()
    data = []
    for c in competitors:
        report = db.execute(
            "SELECT * FROM competitor_reports WHERE competitor_id = ? AND user_id = ? "
            "ORDER BY created_at DESC LIMIT 1",
            (c["id"], user["id"]),
        ).fetchone()
        products = db.execute(
            "SELECT * FROM products WHERE competitor_id = ? AND user_id = ? ORDER BY created_at DESC",
            (c["id"], user["id"]),
        ).fetchall()
        prod_rows = []
        for p in products:
            snaps = db.execute(
                "SELECT * FROM snapshots WHERE product_id = ? ORDER BY checked_at DESC LIMIT 5",
                (p["id"],),
            ).fetchall()
            prod_rows.append({"product": p, "snapshots": snaps})
        report_data = None
        if report:
            report_data = {
                **report,
                "products": json.loads(report["products_json"]),
                "weaknesses": json.loads(report["weaknesses_json"]),
            }
        data.append({"competitor": c, "products": prod_rows, "report": report_data})

    return render_template(
        "dashboard.html",
        user=user,
        data=data,
        summary=plan_limits.usage_summary(db, user),
        competitors=competitors,
        purchasable=config.purchasable_plans(),
    )


@app.route("/competitors/discover", methods=["POST"])
@limiter.limit("6 per hour")
def discover_competitor():
    user = current_user()
    if not user:
        return redirect(url_for("login"))
    db = get_db()
    url = request.form["url"].strip()
    name = request.form.get("name", "").strip()
    if not _is_http_url(url):
        flash("La URL tiene que empezar con http:// o https://")
        return redirect(url_for("dashboard"))

    ok, reason = plan_limits.can_add_competitor(db, user)
    if not ok:
        flash(reason)
        return redirect(url_for("dashboard"))

    left = plan_limits.scrapes_left(db, user)
    if left == 0:
        flash("No te quedan scrapeos disponibles en tu plan.")
        return redirect(url_for("dashboard"))
    max_pages = config.DISCOVERY_MAX_PAGES if left is None else min(config.DISCOVERY_MAX_PAGES, left)

    report = discover_company(
        url,
        max_pages=max_pages,
        max_products=config.DISCOVERY_MAX_PRODUCTS,
    )
    pages_processed = report["pages_processed"]
    if pages_processed == 0:
        flash("No pudimos leer esa URL. No se consumió cupo ni se guardó el competidor.")
        return redirect(url_for("dashboard"))

    db.execute(
        "INSERT INTO competitors (user_id, name, url, created_at) VALUES (?, ?, ?, ?)",
        (
            user["id"],
            name or report["company_name"] or _company_name_from_url(url),
            report["final_url"],
            datetime.now().isoformat(),
        ),
    )
    db.commit()
    competitor = db.execute(
        "SELECT * FROM competitors WHERE user_id = ? ORDER BY id DESC LIMIT 1",
        (user["id"],),
    ).fetchone()

    saved_products = []
    for product in report["products"]:
        ok, _ = plan_limits.can_add_product(db, user)
        if not ok:
            break
        db.execute(
            "INSERT INTO products (user_id, competitor_id, name, url, selector, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (
                user["id"],
                competitor["id"],
                product["name"],
                product["url"],
                product.get("selector") if product.get("selector") != "body" else "[itemprop='price']",
                datetime.now().isoformat(),
            ),
        )
        db.commit()
        saved = db.execute(
            "SELECT * FROM products WHERE user_id = ? ORDER BY id DESC LIMIT 1",
            (user["id"],),
        ).fetchone()
        if product.get("price"):
            db.execute(
                "INSERT INTO snapshots (product_id, value, checked_at) VALUES (?, ?, ?)",
                (saved["id"], product["price"], datetime.now().isoformat()),
            )
            db.commit()
        saved_products.append(product)

    db.execute(
        "INSERT INTO competitor_reports "
        "(user_id, competitor_id, products_json, weaknesses_json, pages_processed, duration_ms, had_error, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            user["id"],
            competitor["id"],
            json.dumps(saved_products, ensure_ascii=False),
            json.dumps(report["weaknesses"], ensure_ascii=False),
            pages_processed,
            report["duration_ms"],
            1 if report["had_error"] else 0,
            datetime.now().isoformat(),
        ),
    )
    db.commit()
    plan_limits.record_usage(
        db,
        user_id=user["id"],
        event_type="analysis",
        pages_processed=pages_processed,
        duration_ms=report["duration_ms"],
        had_error=report["had_error"],
        estimated_cost_usd=config.COST_PER_ANALYSIS_USD * pages_processed,
    )
    if saved_products:
        flash(f"Analisis listo: encontramos {len(saved_products)} producto(s) candidato(s).")
    else:
        flash("Analisis listo, pero no encontramos productos claros en el HTML publico.")
    return redirect(url_for("dashboard"))


@app.route("/competitors/add", methods=["POST"])
def add_competitor():
    user = current_user()
    if not user:
        return redirect(url_for("login"))
    db = get_db()
    url = request.form["url"].strip()
    if not _is_http_url(url):
        flash("La URL tiene que empezar con http:// o https://")
        return redirect(url_for("dashboard"))
    ok, reason = plan_limits.can_add_competitor(db, user)
    if not ok:
        flash(reason)
        return redirect(url_for("dashboard"))
    db.execute(
        "INSERT INTO competitors (user_id, name, url, created_at) VALUES (?, ?, ?, ?)",
        (
            user["id"],
            request.form["name"].strip(),
            url,
            datetime.now().isoformat(),
        ),
    )
    db.commit()
    return redirect(url_for("dashboard"))


@app.route("/competitors/<int:competitor_id>/delete", methods=["POST"])
def delete_competitor(competitor_id):
    user = current_user()
    if not user:
        return redirect(url_for("login"))
    db = get_db()
    # Borra en cascada manual: snapshots -> products -> competitor, solo del dueño.
    products = db.execute(
        "SELECT id FROM products WHERE competitor_id = ? AND user_id = ?",
        (competitor_id, user["id"]),
    ).fetchall()
    for p in products:
        db.execute("DELETE FROM snapshots WHERE product_id = ?", (p["id"],))
    db.execute(
        "DELETE FROM competitor_reports WHERE competitor_id = ? AND user_id = ?",
        (competitor_id, user["id"]),
    )
    db.execute(
        "DELETE FROM products WHERE competitor_id = ? AND user_id = ?",
        (competitor_id, user["id"]),
    )
    db.execute(
        "DELETE FROM competitors WHERE id = ? AND user_id = ?",
        (competitor_id, user["id"]),
    )
    db.commit()
    return redirect(url_for("dashboard"))


@app.route("/products/add", methods=["POST"])
def add_product():
    user = current_user()
    if not user:
        return redirect(url_for("login"))
    db = get_db()
    competitor_id = request.form.get("competitor_id", type=int)
    competitor = db.execute(
        "SELECT * FROM competitors WHERE id = ? AND user_id = ?",
        (competitor_id, user["id"]),
    ).fetchone()
    if not competitor:
        flash("Competidor inválido.")
        return redirect(url_for("dashboard"))

    url = request.form["url"].strip()
    if not _is_http_url(url):
        flash("La URL tiene que empezar con http:// o https://")
        return redirect(url_for("dashboard"))

    ok, reason = plan_limits.can_add_product(db, user)
    if not ok:
        flash(reason)
        return redirect(url_for("dashboard"))

    db.execute(
        "INSERT INTO products (user_id, competitor_id, name, url, selector, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (
            user["id"],
            competitor_id,
            request.form["name"].strip(),
            url,
            request.form["selector"].strip(),
            datetime.now().isoformat(),
        ),
    )
    db.commit()
    return redirect(url_for("dashboard"))


@app.route("/products/<int:product_id>/delete", methods=["POST"])
def delete_product(product_id):
    user = current_user()
    if not user:
        return redirect(url_for("login"))
    db = get_db()
    owned = db.execute(
        "SELECT id FROM products WHERE id = ? AND user_id = ?", (product_id, user["id"])
    ).fetchone()
    if owned:
        db.execute("DELETE FROM snapshots WHERE product_id = ?", (product_id,))
        db.execute("DELETE FROM products WHERE id = ?", (product_id,))
        db.commit()
    return redirect(url_for("dashboard"))


@app.route("/products/<int:product_id>/analyze", methods=["POST"])
@limiter.limit("20 per minute")
def analyze_product(product_id):
    user = current_user()
    if not user:
        return redirect(url_for("login"))
    db = get_db()
    product = db.execute(
        "SELECT * FROM products WHERE id = ? AND user_id = ?", (product_id, user["id"])
    ).fetchone()
    if not product:
        flash("Producto inválido.")
        return redirect(url_for("dashboard"))

    ok, reason = plan_limits.can_analyze(db, user)
    if not ok:
        flash(reason)
        return redirect(url_for("dashboard"))

    _run_analysis(db, user["id"], product)
    return redirect(url_for("dashboard"))


@app.route("/reports/export.csv")
def export_reports_csv():
    """Exporta a CSV los hallazgos (productos y debilidades) de los análisis
    guardados del usuario, una fila por hallazgo. Solo para planes pagos."""
    user = current_user()
    if not user:
        return redirect(url_for("login"))

    plan = config.get_plan(user["plan"])
    if plan["price_usd"] <= 0:
        flash("El export CSV es parte del plan Starter.")
        return redirect(url_for("dashboard"))

    db = get_db()
    reports = db.execute(
        "SELECT r.products_json, r.weaknesses_json, r.created_at, "
        "c.name AS competitor_name, c.url AS competitor_url "
        "FROM competitor_reports r "
        "JOIN competitors c ON c.id = r.competitor_id "
        "WHERE r.user_id = ? "
        "ORDER BY r.created_at ASC",
        (user["id"],),
    ).fetchall()

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["competidor", "url", "tipo", "nombre_o_detalle", "precio", "fecha_analisis"])
    for r in reports:
        products = json.loads(r["products_json"])
        weaknesses = json.loads(r["weaknesses_json"])
        for p in products:
            writer.writerow([
                r["competitor_name"],
                r["competitor_url"],
                "producto",
                p.get("name", ""),
                p.get("price") or "",
                r["created_at"],
            ])
        for w in weaknesses:
            writer.writerow([
                r["competitor_name"],
                r["competitor_url"],
                "debilidad",
                w,
                "",
                r["created_at"],
            ])

    filename = f"competitorwatch-analisis-{datetime.now().strftime('%Y-%m')}.csv"
    return Response(
        buf.getvalue().encode("utf-8-sig"),
        mimetype="text/csv",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


@app.route("/admin/backup")
def admin_backup():
    """Dump completo de la base en JSON, protegido por token. Fail-closed."""
    token = request.args.get("token", "")
    if not config.ADMIN_TOKEN or token != config.ADMIN_TOKEN:
        return {"error": "unauthorized"}, 403
    db = get_db()
    tables = ["users", "competitors", "products", "snapshots", "usage_events", "competitor_reports"]
    dump = {}
    counts = {}
    for t in tables:
        rows = [dict(r) for r in db.execute(f"SELECT * FROM {t}").fetchall()]
        dump[t] = rows
        counts[t] = len(rows)
    return {"generated_at": datetime.now().isoformat(), "counts": counts, **dump}


@app.route("/subscribe/<plan>", methods=["POST"])
def subscribe(plan):
    user = current_user()
    if not user:
        return redirect(url_for("login"))
    # Solo se puede suscribir a planes comprables (los futuros están bloqueados).
    if plan not in config.purchasable_plans():
        flash("Ese plan no está disponible todavía.")
        return redirect(url_for("dashboard"))
    if user["mp_preapproval_id"]:
        flash("Ya tenés un pago iniciado. Esperá la confirmación de Mercado Pago o contactá soporte.")
        return redirect(url_for("dashboard"))
    try:
        sub = billing.create_subscription(
            plan=plan, user_email=user["email"], external_reference=str(user["id"])
        )
    except Exception as e:
        log.error(f"Error creando suscripción para user_id={user['id']} plan={plan}: {e}")
        flash("No se pudo iniciar el pago. Intentá de nuevo en unos minutos.")
        return redirect(url_for("dashboard"))

    db = get_db()
    db.execute(
        "UPDATE users SET mp_preapproval_id = ? WHERE id = ?", (sub["id"], user["id"])
    )
    db.commit()
    return redirect(sub["init_point"])


@app.route("/webhook/mercadopago", methods=["POST"])
@csrf.exempt
def mercadopago_webhook():
    """Mercado Pago avisa acá cuando una suscripción cambia de estado. El plan
    que se activa es el que corresponde a la suscripción, no uno fijo."""
    payload = request.get_json(silent=True) or {}
    preapproval_id = (
        request.args.get("id")
        or payload.get("data", {}).get("id")
        or payload.get("id")
    )
    if not preapproval_id:
        return "", 200

    info = billing.get_subscription_info(preapproval_id)
    if not info:
        return "", 200
    status = info["status"]
    plan_key = info["plan"]  # derivado del monto/reason de la suscripción

    db = get_db()
    now = datetime.now().isoformat()
    # El gate de nuevos checkouts es `purchasable_plans()`, pero una
    # preapproval existente y autorizada se honra aunque ese gate se haya
    # apagado después. Evita cobrar y dejar al usuario en Gratis.
    if status == "authorized" and plan_key in config.billable_plans():
        db.execute(
            "UPDATE users SET plan = ?, plan_updated_at = ? WHERE mp_preapproval_id = ?",
            (plan_key, now, preapproval_id),
        )
        db.commit()
    elif status in ("cancelled", "paused"):
        db.execute(
            "UPDATE users SET plan = ?, plan_updated_at = ? WHERE mp_preapproval_id = ?",
            (config.DEFAULT_PLAN, now, preapproval_id),
        )
        db.commit()
    return "", 200


init_db()

if os.getenv("WERKZEUG_RUN_MAIN") != "true":
    # Evita duplicar el scheduler con el reloader de debug de Flask.
    start_scheduler()

if __name__ == "__main__":
    app.run(debug=True, port=5000)
