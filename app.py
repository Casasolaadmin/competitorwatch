"""
Competitor Price Watch - SaaS
------------------------------
App web multi-usuario: cada usuario registra URLs de competidores (pricing
pages), el scraper las revisa periódicamente y guarda el historial. El
usuario ve un dashboard con los cambios de precio. Signup con plan pago
(Stripe Checkout).
"""

import os
from datetime import datetime

from flask import Flask, render_template, request, redirect, url_for, session, flash
from flask_wtf import CSRFProtect
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from werkzeug.security import generate_password_hash, check_password_hash

import config
from scraper import fetch_value
import billing
from scheduler import start_scheduler
from db import get_db, close_db, init_db

app = Flask(__name__)
app.secret_key = config.SECRET_KEY
app.teardown_appcontext(close_db)

csrf = CSRFProtect(app)
limiter = Limiter(get_remote_address, app=app, storage_uri="memory://")


def current_user():
    uid = session.get("user_id")
    if not uid:
        return None
    db = get_db()
    return db.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()


@app.route("/")
def home():
    return render_template("landing.html", user=current_user())


@app.route("/signup", methods=["GET", "POST"])
def signup():
    if request.method == "POST":
        email = request.form["email"].strip().lower()
        password = request.form["password"]
        db = get_db()
        existing = db.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()
        if existing:
            flash("Ese email ya está registrado.")
            return redirect(url_for("signup"))
        db.execute(
            "INSERT INTO users (email, password_hash, plan, created_at) VALUES (?, ?, 'trial', ?)",
            (email, generate_password_hash(password), datetime.now().isoformat()),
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
        "SELECT * FROM competitors WHERE user_id = ? ORDER BY created_at DESC", (user["id"],)
    ).fetchall()
    data = []
    for c in competitors:
        snaps = db.execute(
            "SELECT * FROM snapshots WHERE competitor_id = ? ORDER BY checked_at DESC LIMIT 10",
            (c["id"],),
        ).fetchall()
        data.append({"competitor": c, "snapshots": snaps})
    return render_template("dashboard.html", user=user, data=data)


@app.route("/competitors/add", methods=["POST"])
def add_competitor():
    user = current_user()
    if not user:
        return redirect(url_for("login"))
    db = get_db()
    limit = 3 if user["plan"] == "trial" else 999
    count = db.execute(
        "SELECT COUNT(*) AS c FROM competitors WHERE user_id = ?", (user["id"],)
    ).fetchone()["c"]
    if count >= limit:
        flash("Llegaste al límite de competidores de tu plan. Mejorá tu plan para agregar más.")
        return redirect(url_for("dashboard"))
    db.execute(
        "INSERT INTO competitors (user_id, name, url, selector, created_at) VALUES (?, ?, ?, ?, ?)",
        (
            user["id"],
            request.form["name"].strip(),
            request.form["url"].strip(),
            request.form["selector"].strip(),
            datetime.now().isoformat(),
        ),
    )
    db.commit()
    return redirect(url_for("dashboard"))


@app.route("/competitors/<int:competitor_id>/check", methods=["POST"])
@limiter.limit("20 per minute")
def check_now(competitor_id):
    user = current_user()
    if not user:
        return redirect(url_for("login"))
    db = get_db()
    competitor = db.execute(
        "SELECT * FROM competitors WHERE id = ? AND user_id = ?", (competitor_id, user["id"])
    ).fetchone()
    if competitor:
        value = fetch_value(competitor["url"], competitor["selector"])
        db.execute(
            "INSERT INTO snapshots (competitor_id, value, checked_at) VALUES (?, ?, ?)",
            (competitor_id, value, datetime.now().isoformat()),
        )
        db.commit()
    return redirect(url_for("dashboard"))


@app.route("/admin/backup")
def admin_backup():
    """Dump completo de la base en JSON, protegido por token. Fail-closed:
    si ADMIN_TOKEN no está seteado o no coincide, no devuelve nada."""
    token = request.args.get("token", "")
    if not config.ADMIN_TOKEN or token != config.ADMIN_TOKEN:
        return {"error": "unauthorized"}, 403
    db = get_db()
    users = [dict(r) for r in db.execute("SELECT * FROM users").fetchall()]
    competitors = [dict(r) for r in db.execute("SELECT * FROM competitors").fetchall()]
    snapshots = [dict(r) for r in db.execute("SELECT * FROM snapshots").fetchall()]
    return {
        "generated_at": datetime.now().isoformat(),
        "counts": {
            "users": len(users),
            "competitors": len(competitors),
            "snapshots": len(snapshots),
        },
        "users": users,
        "competitors": competitors,
        "snapshots": snapshots,
    }


@app.route("/subscribe/<plan>")
def subscribe(plan):
    user = current_user()
    if not user:
        return redirect(url_for("login"))
    if plan not in config.PLAN_PRICES:
        flash("Plan inválido.")
        return redirect(url_for("dashboard"))
    try:
        sub = billing.create_subscription(
            plan=plan, user_email=user["email"], external_reference=str(user["id"])
        )
    except Exception as e:
        flash(f"No se pudo iniciar el pago: {e}")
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
    """Mercado Pago llama acá cuando una suscripción cambia de estado
    (autorizada, cancelada, etc). Actualizamos el plan del usuario."""
    payload = request.get_json(silent=True) or {}
    preapproval_id = (
        request.args.get("id")
        or payload.get("data", {}).get("id")
        or payload.get("id")
    )
    if not preapproval_id:
        return "", 200

    status = billing.get_subscription_status(preapproval_id)
    db = get_db()
    if status == "authorized":
        db.execute(
            "UPDATE users SET plan = 'pro' WHERE mp_preapproval_id = ?",
            (preapproval_id,),
        )
        db.commit()
    elif status == "cancelled":
        db.execute(
            "UPDATE users SET plan = 'trial' WHERE mp_preapproval_id = ?",
            (preapproval_id,),
        )
        db.commit()
    return "", 200


@app.route("/competitors/<int:competitor_id>/delete", methods=["POST"])
def delete_competitor(competitor_id):
    user = current_user()
    if not user:
        return redirect(url_for("login"))
    db = get_db()
    db.execute(
        "DELETE FROM competitors WHERE id = ? AND user_id = ?", (competitor_id, user["id"])
    )
    db.execute(
        "DELETE FROM snapshots WHERE competitor_id = ?", (competitor_id,)
    )
    db.commit()
    return redirect(url_for("dashboard"))


init_db()

if os.getenv("WERKZEUG_RUN_MAIN") != "true":
    # Evita duplicar el scheduler con el reloader de debug de Flask.
    start_scheduler()

if __name__ == "__main__":
    app.run(debug=True, port=5000)
