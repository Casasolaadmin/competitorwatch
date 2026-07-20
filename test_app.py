"""
Pruebas mínimas: autenticación, aislamiento entre usuarios, y que la
capa de base de datos elige el backend correcto según DATABASE_URL.
Corren contra SQLite en un archivo temporal, no tocan producción.
"""

import os
import re
import tempfile

import pytest


@pytest.fixture()
def client(monkeypatch):
    db_fd, db_path = tempfile.mkstemp()
    monkeypatch.setenv("SQLITE_PATH", db_path)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("SECRET_KEY", "test-secret-key")
    monkeypatch.setenv("ADMIN_TOKEN", "test-admin-token")
    monkeypatch.setenv("MP_ACCESS_TOKEN", "TEST-fake")

    import importlib
    import config, db, app as app_module

    importlib.reload(config)
    importlib.reload(db)
    importlib.reload(app_module)

    app_module.app.config.update(TESTING=True)
    with app_module.app.test_client() as c:
        yield c, app_module

    os.close(db_fd)
    os.unlink(db_path)


def _csrf_token(html: str) -> str:
    m = re.search(r'name="csrf_token" value="([^"]*)"', html)
    assert m, "no se encontró csrf_token en la página"
    return m.group(1)


def _signup(client, email, password="abc12345"):
    page = client.get("/signup").get_data(as_text=True)
    token = _csrf_token(page)
    return client.post(
        "/signup",
        data={"csrf_token": token, "email": email, "password": password},
        follow_redirects=False,
    )


def _login(client, email, password="abc12345"):
    page = client.get("/login").get_data(as_text=True)
    token = _csrf_token(page)
    return client.post(
        "/login",
        data={"csrf_token": token, "email": email, "password": password},
        follow_redirects=False,
    )


def test_signup_creates_session_and_redirects_to_dashboard(client):
    c, _ = client
    resp = _signup(c, "user1@test.com")
    assert resp.status_code == 302
    assert "/dashboard" in resp.headers["Location"]


def test_login_wrong_password_fails(client):
    c, _ = client
    _signup(c, "user2@test.com")
    c.get("/logout")
    resp = _login(c, "user2@test.com", password="incorrecta")
    assert resp.status_code == 302
    dashboard = c.get("/dashboard", follow_redirects=False)
    # sin sesión válida, /dashboard redirige a /login
    assert "/login" in dashboard.headers["Location"]


def test_login_correct_password_succeeds(client):
    c, _ = client
    _signup(c, "user3@test.com")
    c.get("/logout")
    resp = _login(c, "user3@test.com")
    assert resp.status_code == 302
    assert "/dashboard" in resp.headers["Location"]


def test_signup_duplicate_email_rejected(client):
    c, _ = client
    _signup(c, "dup@test.com")
    c.get("/logout")
    resp = _signup(c, "dup@test.com")
    # Se re-renderiza el form de signup, no crea un segundo usuario
    assert resp.status_code == 302
    assert "/signup" in resp.headers["Location"]


def test_users_cannot_see_each_others_competitors(client):
    c, app_module = client

    _signup(c, "alice@test.com")
    page = c.get("/dashboard").get_data(as_text=True)
    token = _csrf_token(page)
    c.post(
        "/competitors/add",
        data={
            "csrf_token": token,
            "name": "Competidor de Alice",
            "url": "https://example.com",
            "selector": "h1",
        },
    )
    c.get("/logout")

    _signup(c, "bob@test.com")
    dashboard_bob = c.get("/dashboard").get_data(as_text=True)
    assert "Competidor de Alice" not in dashboard_bob


def test_trial_plan_limited_to_three_competitors(client):
    c, _ = client
    _signup(c, "limite@test.com")

    for i in range(3):
        page = c.get("/dashboard").get_data(as_text=True)
        token = _csrf_token(page)
        c.post(
            "/competitors/add",
            data={
                "csrf_token": token,
                "name": f"Competidor {i}",
                "url": "https://example.com",
                "selector": "h1",
            },
        )

    page = c.get("/dashboard").get_data(as_text=True)
    token = _csrf_token(page)
    c.post(
        "/competitors/add",
        data={
            "csrf_token": token,
            "name": "Competidor 4 (no debería crearse)",
            "url": "https://example.com",
            "selector": "h1",
        },
    )
    admin_resp = c.get("/admin/backup?token=test-admin-token")
    counts = admin_resp.get_json()["counts"]
    assert counts["competitors"] == 3


def test_admin_backup_requires_correct_token(client):
    c, _ = client
    assert c.get("/admin/backup").status_code == 403
    assert c.get("/admin/backup?token=incorrecto").status_code == 403
    assert c.get("/admin/backup?token=test-admin-token").status_code == 200


def test_ssrf_guard_blocks_localhost():
    from scraper import fetch_value

    result = fetch_value("http://127.0.0.1/", "body")
    assert result is None


def test_db_backend_selection(monkeypatch):
    import importlib
    import config, db

    monkeypatch.delenv("DATABASE_URL", raising=False)
    importlib.reload(config)
    importlib.reload(db)
    assert db.IS_POSTGRES is False

    monkeypatch.setenv("DATABASE_URL", "postgresql://fake:fake@localhost/fake")
    importlib.reload(config)
    importlib.reload(db)
    assert db.IS_POSTGRES is True

    monkeypatch.delenv("DATABASE_URL", raising=False)
    importlib.reload(config)
    importlib.reload(db)
