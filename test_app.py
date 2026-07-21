"""
Pruebas de la etapa Starter: límites por plan, análisis gratuitos, activación
y cancelación de suscripción, y evasión de límites.

Corren contra SQLite temporal, sin red (fetch_value mockeado) y con CSRF/rate
limit desactivados para aislar la lógica de negocio.
"""

import importlib
import os
import tempfile
from datetime import datetime, timedelta

import pytest


@pytest.fixture()
def ctx(monkeypatch):
    db_fd, db_path = tempfile.mkstemp()
    monkeypatch.setenv("SQLITE_PATH", db_path)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("SECRET_KEY", "test-secret-key")
    monkeypatch.setenv("ADMIN_TOKEN", "test-admin-token")
    monkeypatch.setenv("MP_ACCESS_TOKEN", "TEST-fake")

    import config, db, plan_limits, billing, accounts, app as app_module
    for m in (config, db, plan_limits, billing, accounts, app_module):
        importlib.reload(m)

    app_module.app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)
    app_module.limiter.enabled = False
    # Sin red: el análisis devuelve un valor fijo.
    monkeypatch.setattr(app_module, "fetch_value", lambda url, selector: "PRECIO-100")

    with app_module.app.test_client() as c:
        yield c, app_module, db

    os.close(db_fd)
    os.unlink(db_path)


# ---------- helpers ----------

def signup(c, email, password="abc12345"):
    return c.post("/signup", data={"email": email, "password": password})


def add_competitor(c, name="Comp", url="https://example.com"):
    return c.post("/competitors/add", data={"name": name, "url": url})


def add_product(c, competitor_id, name="Prod", url="https://example.com/p", selector=".price"):
    return c.post(
        "/products/add",
        data={"competitor_id": competitor_id, "name": name, "url": url, "selector": selector},
    )


def backup(c):
    return c.get("/admin/backup?token=test-admin-token").get_json()


def first_competitor_id(c):
    return backup(c)["competitors"][0]["id"]


def set_plan(db, plan, preapproval_id=None):
    conn = db.get_connection()
    conn.execute(
        "UPDATE users SET plan = ?, mp_preapproval_id = ?",
        (plan, preapproval_id),
    )
    conn.commit()
    conn.close()


# ---------- auth básica ----------

def test_signup_starts_on_free_plan(ctx):
    c, _, _ = ctx
    resp = signup(c, "u1@test.com")
    assert resp.status_code == 302
    assert backup(c)["users"][0]["plan"] == "free"


def test_signup_rejects_empty_credentials(ctx):
    c, _, _ = ctx
    resp = signup(c, "", password="")
    assert resp.status_code == 302
    assert backup(c)["counts"]["users"] == 0


# ---------- límite de análisis gratuitos ----------

def test_free_plan_blocks_after_three_analyses(ctx):
    c, _, _ = ctx
    signup(c, "free@test.com")
    add_competitor(c)
    cid = first_competitor_id(c)
    add_product(c, cid)
    pid = backup(c)["products"][0]["id"]

    for _ in range(3):
        c.post(f"/products/{pid}/analyze")
    c.post(f"/products/{pid}/analyze")  # el 4º debe quedar bloqueado

    analyses = [e for e in backup(c)["usage_events"] if e["event_type"] == "analysis"]
    assert len(analyses) == 3
    assert backup(c)["counts"]["snapshots"] == 3


def test_monthly_analysis_limit_renews_each_calendar_month(ctx):
    c, _, db = ctx
    signup(c, "renew@test.com")
    add_competitor(c)
    cid = first_competitor_id(c)
    add_product(c, cid)
    pid = backup(c)["products"][0]["id"]
    uid = backup(c)["users"][0]["id"]

    # 3 análisis "del mes pasado" insertados directo en la base (simula cupo ya
    # gastado antes). No deberían descontar del cupo del mes en curso.
    conn = db.get_connection()
    last_month = (datetime.now() - timedelta(days=32)).isoformat()
    for _ in range(3):
        conn.execute(
            "INSERT INTO usage_events "
            "(user_id, event_type, pages_processed, duration_ms, had_error, estimated_cost_usd, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (uid, "analysis", 1, 0, 0, 0.0, last_month),
        )
    conn.commit()
    conn.close()

    # El usuario free todavía puede hacer sus 3 análisis de ESTE mes.
    for _ in range(3):
        resp = c.post(f"/products/{pid}/analyze")
        assert resp.status_code == 302
    c.post(f"/products/{pid}/analyze")  # el 4º de este mes debe bloquearse

    data = backup(c)
    assert data["counts"]["usage_events"] == 6  # 3 del mes pasado + 3 de este mes
    assert data["counts"]["snapshots"] == 3  # el mes pasado no generó snapshot nuevo


# ---------- límites de competidores / productos por plan ----------

def test_free_plan_competitor_limit_is_one(ctx):
    c, _, _ = ctx
    signup(c, "c@test.com")
    add_competitor(c, name="A")
    add_competitor(c, name="B")  # debe bloquearse (free = 1)
    assert backup(c)["counts"]["competitors"] == 1


def test_free_plan_product_limit_is_three(ctx):
    c, _, _ = ctx
    signup(c, "p@test.com")
    add_competitor(c)
    cid = first_competitor_id(c)
    for i in range(5):
        add_product(c, cid, name=f"P{i}", url=f"https://example.com/p{i}")
    assert backup(c)["counts"]["products"] == 3


def test_starter_plan_allows_more_than_free(ctx):
    c, _, db = ctx
    signup(c, "s@test.com")
    set_plan(db, "starter")
    add_competitor(c, name="A")
    add_competitor(c, name="B")
    add_competitor(c, name="C")  # free bloquearía en 1; starter permite 5
    assert backup(c)["counts"]["competitors"] == 3


def test_starter_plan_allows_up_to_fifty_scrapes(ctx):
    c, _, db = ctx
    signup(c, "sa@test.com")
    set_plan(db, "starter")
    add_competitor(c)
    cid = first_competitor_id(c)
    add_product(c, cid)
    pid = backup(c)["products"][0]["id"]
    for _ in range(51):
        c.post(f"/products/{pid}/analyze")
    assert backup(c)["counts"]["snapshots"] == 50


def test_company_discovery_creates_report_products_and_usage(ctx, monkeypatch):
    c, app_module, _ = ctx
    signup(c, "discover@test.com")
    monkeypatch.setattr(
        app_module,
        "discover_company",
        lambda url, max_pages, max_products: {
            "company_name": "Demo Shop",
            "final_url": "https://example.com",
            "products": [
                {
                    "name": "Producto Estrella",
                    "url": "https://example.com/producto",
                    "price": "$100",
                    "selector": "[itemprop='price']",
                    "score": 10,
                    "source": "schema",
                }
            ],
            "weaknesses": ["No se detecto meta description clara en la home."],
            "pages_processed": 3,
            "duration_ms": 120,
            "had_error": False,
            "error": None,
        },
    )
    resp = c.post("/competitors/discover", data={"url": "https://example.com"})
    assert resp.status_code == 302
    data = backup(c)
    assert data["counts"]["competitors"] == 1
    assert data["counts"]["products"] == 1
    assert data["counts"]["snapshots"] == 1
    assert data["counts"]["usage_events"] == 1
    assert data["counts"]["competitor_reports"] == 1
    assert data["usage_events"][0]["pages_processed"] == 3
    dash = c.get("/dashboard").get_data(as_text=True)
    assert "Producto Estrella" in dash
    assert "Debilidades y oportunidades" in dash


# ---------- export CSV para CRM (solo plan pago) ----------

def _discover_payload():
    return {
        "company_name": "Demo Shop",
        "final_url": "https://example.com",
        "products": [
            {
                "name": "Producto Estrella",
                "url": "https://example.com/producto",
                "price": "$100",
                "selector": "[itemprop='price']",
                "score": 10,
                "source": "schema",
            }
        ],
        "weaknesses": ["No se detecto meta description clara en la home."],
        "pages_processed": 3,
        "duration_ms": 120,
        "had_error": False,
        "error": None,
    }


def test_export_csv_requires_login(ctx):
    c, _, _ = ctx
    resp = c.get("/reports/export.csv")
    assert resp.status_code == 302
    assert "/login" in resp.headers["Location"]


def test_export_csv_blocked_for_free_plan(ctx):
    c, _, _ = ctx
    signup(c, "freecsv@test.com")
    resp = c.get("/reports/export.csv")
    assert resp.status_code == 302
    assert "/dashboard" in resp.headers["Location"]


def test_export_csv_starter_with_no_reports_is_header_only(ctx):
    c, _, db = ctx
    signup(c, "emptycsv@test.com")
    set_plan(db, "starter")
    resp = c.get("/reports/export.csv")
    assert resp.status_code == 200
    assert resp.content_type.startswith("text/csv")
    body = resp.data.decode("utf-8-sig")
    lines = [ln for ln in body.splitlines() if ln.strip()]
    assert lines == ["competidor,url,tipo,nombre_o_detalle,precio,fecha_analisis"]


def test_export_csv_starter_downloads_findings(ctx, monkeypatch):
    c, app_module, db = ctx
    signup(c, "startercsv@test.com")
    set_plan(db, "starter")
    monkeypatch.setattr(
        app_module, "discover_company", lambda url, max_pages, max_products: _discover_payload()
    )
    c.post("/competitors/discover", data={"url": "https://example.com"})

    resp = c.get("/reports/export.csv")
    assert resp.status_code == 200
    assert resp.content_type.startswith("text/csv")
    assert "attachment" in resp.headers["Content-Disposition"]
    assert ".csv" in resp.headers["Content-Disposition"]

    body = resp.data.decode("utf-8-sig")
    lines = [ln for ln in body.splitlines() if ln.strip()]
    assert lines[0] == "competidor,url,tipo,nombre_o_detalle,precio,fecha_analisis"
    assert "Demo Shop,https://example.com,producto,Producto Estrella,$100," in lines[1]
    assert (
        "Demo Shop,https://example.com,debilidad,"
        "No se detecto meta description clara en la home.,,"
    ) in lines[2]


# ---------- suscripción: activación y cancelación ----------

def test_webhook_authorized_activates_paid_plan(ctx, monkeypatch):
    c, app_module, db = ctx
    signup(c, "pay@test.com")
    set_plan(db, "free", preapproval_id="PRE-123")
    monkeypatch.setattr(
        app_module.billing, "get_subscription_info",
        lambda pid: {"status": "authorized", "plan": "starter"},
    )
    c.post("/webhook/mercadopago", json={"data": {"id": "PRE-123"}})
    assert backup(c)["users"][0]["plan"] == "starter"


def test_webhook_cancelled_reverts_to_free(ctx, monkeypatch):
    c, app_module, db = ctx
    signup(c, "cancel@test.com")
    set_plan(db, "starter", preapproval_id="PRE-999")
    monkeypatch.setattr(
        app_module.billing, "get_subscription_info",
        lambda pid: {"status": "cancelled", "plan": "starter"},
    )
    c.post("/webhook/mercadopago", json={"data": {"id": "PRE-999"}})
    assert backup(c)["users"][0]["plan"] == "free"


def test_cannot_subscribe_to_inactive_plan(ctx):
    c, _, _ = ctx
    signup(c, "future@test.com")
    resp = c.post("/subscribe/pro")  # 'pro' no es purchasable todavía
    assert resp.status_code == 302
    assert "/dashboard" in resp.headers["Location"]


def test_test_credentials_disable_starter_checkout(ctx):
    c, _, _ = ctx
    signup(c, "test-checkout@test.com")
    resp = c.post("/subscribe/starter")
    assert resp.status_code == 302
    assert "/dashboard" in resp.headers["Location"]


def test_subscribe_does_not_create_duplicate_preapproval(ctx, monkeypatch):
    c, app_module, db = ctx
    monkeypatch.setenv("MP_PAYMENTS_ENABLED", "true")
    monkeypatch.setenv("MP_ACCESS_TOKEN", "APP_USR-prod")
    importlib.reload(app_module.config)
    signup(c, "dup-pay@test.com")
    calls = []

    def fake_create_subscription(plan, user_email, external_reference):
        calls.append((plan, user_email, external_reference))
        return {"id": f"PRE-{len(calls)}", "init_point": "https://mp.test/checkout"}

    monkeypatch.setattr(app_module.billing, "create_subscription", fake_create_subscription)
    first = c.post("/subscribe/starter")
    second = c.post("/subscribe/starter")
    assert first.status_code == 302
    assert second.status_code == 302
    assert len(calls) == 1
    assert backup(c)["users"][0]["mp_preapproval_id"] == "PRE-1"


# ---------- evasión de límites ----------

def test_gmail_plus_tag_cannot_create_duplicate_account(ctx):
    c, _, _ = ctx
    signup(c, "juan.perez+uno@gmail.com")
    c.get("/logout")
    signup(c, "juanperez+dos@gmail.com")  # misma cuenta normalizada
    assert backup(c)["counts"]["users"] == 1


def test_direct_requests_cannot_exceed_product_limit(ctx):
    c, _, _ = ctx
    signup(c, "evasion@test.com")
    add_competitor(c)
    cid = first_competitor_id(c)
    for i in range(10):  # martillo directo al endpoint; backend corta en 3
        add_product(c, cid, name=f"X{i}", url=f"https://example.com/x{i}")
    assert backup(c)["counts"]["products"] == 3


def test_analysis_limit_enforced_server_side(ctx):
    c, _, _ = ctx
    signup(c, "cheat@test.com")
    add_competitor(c)
    cid = first_competitor_id(c)
    add_product(c, cid)
    pid = backup(c)["products"][0]["id"]
    for _ in range(10):
        c.post(f"/products/{pid}/analyze")
    analyses = [e for e in backup(c)["usage_events"] if e["event_type"] == "analysis"]
    assert len(analyses) == 3


# ---------- validación de URL (defensa contra javascript:/data: guardadas) ----------

def test_competitor_rejects_non_http_url(ctx):
    c, _, _ = ctx
    signup(c, "urltest@test.com")
    add_competitor(c, name="Malo", url="javascript:alert(1)")
    assert backup(c)["counts"]["competitors"] == 0


def test_product_rejects_non_http_url(ctx):
    c, _, _ = ctx
    signup(c, "urltest2@test.com")
    add_competitor(c)
    cid = first_competitor_id(c)
    add_product(c, cid, url="data:text/html,<script>1</script>")
    assert backup(c)["counts"]["products"] == 0


def test_invalid_css_selector_does_not_500(monkeypatch):
    import scraper

    class Response:
        is_redirect = False
        is_permanent_redirect = False
        text = "<html><body><span class='price'>$100</span></body></html>"

        def raise_for_status(self):
            return None

    monkeypatch.setattr(scraper, "_assert_public_url", lambda url: None)
    monkeypatch.setattr(scraper.requests, "get", lambda *args, **kwargs: Response())
    assert scraper.fetch_value("https://example.com", "[") is None


# ---------- seguridad heredada ----------

def test_admin_backup_requires_token(ctx):
    c, _, _ = ctx
    assert c.get("/admin/backup").status_code == 403
    assert c.get("/admin/backup?token=mal").status_code == 403
    assert c.get("/admin/backup?token=test-admin-token").status_code == 200


def test_users_isolated(ctx):
    c, _, _ = ctx
    signup(c, "alice@test.com")
    add_competitor(c, name="Solo de Alice")
    c.get("/logout")
    signup(c, "bob@test.com")
    dash = c.get("/dashboard").get_data(as_text=True)
    assert "Solo de Alice" not in dash


# ---------- moneda de cobro (USD vs ARS) ----------

def test_plan_charge_amount_currency_selection(monkeypatch):
    import importlib
    import config

    # ARS con precio en pesos definido: usa ese monto.
    monkeypatch.setenv("MP_CURRENCY", "ARS")
    monkeypatch.setenv("MP_STARTER_PRICE_ARS", "12500")
    importlib.reload(config)
    assert config.plan_charge_amount("starter") == 12500.0

    # ARS sin precio en pesos: corta con error claro (no cobra 9 pesos).
    monkeypatch.delenv("MP_STARTER_PRICE_ARS")
    importlib.reload(config)
    with pytest.raises(RuntimeError):
        config.plan_charge_amount("starter")

    # Default USD: usa el price_usd del plan.
    monkeypatch.undo()
    importlib.reload(config)
    assert config.plan_charge_amount("starter") == 9.0
