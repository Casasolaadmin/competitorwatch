"""
Pruebas de discovery.py: descubrimiento via sitemap.xml (con fallback a links
de la home), cortesia (delay configurable entre requests), reintento con
backoff ante fallas de red, y extraccion de productos via JSON-LD.

Sin red real: se mockea `requests.get` (dentro del modulo discovery) con un
"script" de respuestas por URL, y se bypasea la resolucion DNS de
_assert_public_url (esa proteccion vive en scraper.py, no se duplica aqui).
"""

from __future__ import annotations

from pathlib import Path

import pytest
import requests

import discovery

FIXTURES_DIR = Path(__file__).parent / "tests_fixtures"


class FakeResponse:
    """Un doble minimo de requests.Response, suficiente para _fetch_page."""

    def __init__(self, text="", status_code=200, headers=None):
        self.text = text
        self.status_code = status_code
        self.headers = headers or {}
        has_location = "Location" in self.headers
        self.is_redirect = has_location and status_code in (301, 302, 303, 307, 308)
        self.is_permanent_redirect = has_location and status_code in (301, 308)

    def raise_for_status(self):
        if self.status_code >= 400:
            err = requests.HTTPError(f"{self.status_code} Error")
            err.response = self
            raise err


def _script(responses: dict):
    """Fake `requests.get` que consume, por URL, una cola de respuestas o
    excepciones en orden de llamada (si se agota la cola, repite la ultima).
    Lanza AssertionError ante una URL no scripteada, para detectar fetches
    inesperados (p. ej. requests reales que se cuelan)."""
    calls: dict[str, int] = {}

    def fake_get(url, headers=None, timeout=None, allow_redirects=None):
        calls[url] = calls.get(url, 0) + 1
        idx = calls[url] - 1
        queue = responses.get(url)
        if queue is None:
            raise AssertionError(f"URL no scripteada en el test: {url}")
        entry = queue[idx] if idx < len(queue) else queue[-1]
        if isinstance(entry, Exception):
            raise entry
        return entry

    fake_get.calls = calls
    return fake_get


@pytest.fixture(autouse=True)
def _no_delay(monkeypatch):
    """Cortesia en 0 durante los tests: corren rapido y deterministico."""
    monkeypatch.setattr(discovery, "DISCOVERY_DELAY_SECONDS", 0.0)


@pytest.fixture(autouse=True)
def _no_ssrf_dns(monkeypatch):
    """_assert_public_url hace resolucion DNS real; los tests usan hosts
    ficticios (*.test), asi que se bypasea aqui (la logica SSRF en si ya
    vive y se prueba en scraper.py, no se duplica en este modulo)."""
    monkeypatch.setattr(discovery, "_assert_public_url", lambda url: None)


def _not_found():
    return FakeResponse("Not Found", status_code=404)


# ---------- (a) sitemap presente: prioriza URLs del sitemap ----------

def test_sitemap_present_prioritizes_sitemap_products(monkeypatch):
    base = "https://sitemap-shop.test"
    home_html = """
    <html><head><title>Sitemap Shop</title></head>
    <body>
      <h1>Sitemap Shop</h1>
      <a href="/producto-solo-en-home">Producto que no deberia aparecer</a>
    </body></html>
    """
    sitemap_index = """<?xml version="1.0" encoding="UTF-8"?>
    <sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
      <sitemap><loc>https://sitemap-shop.test/sitemap-productos.xml</loc></sitemap>
    </sitemapindex>
    """
    nested_sitemap = """<?xml version="1.0" encoding="UTF-8"?>
    <urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
      <url><loc>https://sitemap-shop.test/productos/silla-nordica</loc></url>
      <url><loc>https://sitemap-shop.test/productos/mesa-roble</loc></url>
      <url><loc>https://sitemap-shop.test/blog/tendencias</loc></url>
    </urlset>
    """
    product_a = "<html><body><h1>Silla Nordica</h1><span class='price'>$ 50000</span></body></html>"
    product_b = "<html><body><h1>Mesa de Roble</h1><span class='price'>$ 120000</span></body></html>"

    fake_get = _script({
        base: [FakeResponse(home_html)],
        f"{base}/sitemap.xml": [FakeResponse(sitemap_index)],
        "https://sitemap-shop.test/sitemap-productos.xml": [FakeResponse(nested_sitemap)],
        "https://sitemap-shop.test/productos/silla-nordica": [FakeResponse(product_a)],
        "https://sitemap-shop.test/productos/mesa-roble": [FakeResponse(product_b)],
    })
    monkeypatch.setattr(discovery.requests, "get", fake_get)

    report = discovery.discover_company(base, max_pages=5, max_products=6)

    urls = {p["url"] for p in report["products"]}
    assert "https://sitemap-shop.test/productos/silla-nordica" in urls
    assert "https://sitemap-shop.test/productos/mesa-roble" in urls
    assert "https://sitemap-shop.test/blog/tendencias" not in urls
    assert "https://sitemap-shop.test/producto-solo-en-home" not in urls
    assert not report["had_error"]
    sources = {p.get("source") for p in report["products"]}
    assert "sitemap" in sources


# ---------- (b) sin sitemap: fallback a links de la home ----------

def test_no_sitemap_falls_back_to_home_links(monkeypatch):
    base = "https://sin-sitemap.test"
    home_html = """
    <html><head><title>Sin Sitemap</title></head>
    <body>
      <h1>Tienda Sin Sitemap</h1>
      <a href="/producto/campera-polar">Campera Polar $ 20000</a>
      <a href="/blog/post-1">Blog post</a>
    </body></html>
    """
    product_html = "<html><body><h1>Campera Polar</h1><span class='price'>$ 20000</span></body></html>"

    fake_get = _script({
        base: [FakeResponse(home_html)],
        f"{base}/sitemap.xml": [_not_found()],
        "https://sin-sitemap.test/producto/campera-polar": [FakeResponse(product_html)],
    })
    monkeypatch.setattr(discovery.requests, "get", fake_get)

    report = discovery.discover_company(base, max_pages=5, max_products=6)

    urls = {p["url"] for p in report["products"]}
    assert "https://sin-sitemap.test/producto/campera-polar" in urls
    assert "https://sin-sitemap.test/blog/post-1" not in urls
    assert not report["had_error"]
    # el sitemap devolvio 404 (4xx): no se debe haber reintentado
    assert fake_get.calls[f"{base}/sitemap.xml"] == 1


# ---------- (c) extraccion JSON-LD desde fixture HTML realista ----------

def test_json_ld_extraction_from_fixture(monkeypatch):
    base = "https://tienda-ejemplo.test"
    html = (FIXTURES_DIR / "tienda_ejemplo.html").read_text(encoding="utf-8")

    fake_get = _script({
        base: [FakeResponse(html)],
        f"{base}/sitemap.xml": [_not_found()],
    })
    monkeypatch.setattr(discovery.requests, "get", fake_get)

    # max_pages=1: la home ya consume el cupo, asi que no se refetchean las
    # paginas de producto individuales (el foco de este test es la
    # extraccion JSON-LD en si).
    report = discovery.discover_company(base, max_pages=1, max_products=6)

    schema_products = [p for p in report["products"] if p.get("source") == "schema"]
    names = {p["name"] for p in schema_products}
    prices = {p["name"]: p["price"] for p in schema_products}
    assert "Campera de cuero Aviador" in names
    assert "Zapatillas Urban Runner" in names
    assert prices["Campera de cuero Aviador"] == "45999.00"
    assert prices["Zapatillas Urban Runner"] == "38500.00"
    assert report["pages_processed"] == 1
    assert not report["had_error"]


# ---------- (d) backoff: primer fetch falla, segundo funciona ----------

def test_backoff_retries_once_after_network_error(monkeypatch):
    base = "https://backoff-shop.test"
    home_html = "<html><head><title>Backoff Shop</title></head><body><h1>Backoff Shop</h1></body></html>"

    fake_get = _script({
        base: [requests.ConnectionError("fallo de red simulado"), FakeResponse(home_html)],
        f"{base}/sitemap.xml": [_not_found()],
    })
    monkeypatch.setattr(discovery.requests, "get", fake_get)

    report = discovery.discover_company(base, max_pages=1, max_products=3)

    assert fake_get.calls[base] == 2
    assert not report["had_error"]
    assert report["error"] is None
    assert report["pages_processed"] == 1


def test_backoff_does_not_retry_4xx(monkeypatch):
    base = "https://client-error-shop.test"

    fake_get = _script({
        base: [FakeResponse("forbidden", status_code=403)],
        f"{base}/sitemap.xml": [_not_found()],
    })
    monkeypatch.setattr(discovery.requests, "get", fake_get)

    report = discovery.discover_company(base, max_pages=1, max_products=3)

    assert fake_get.calls[base] == 1
    assert report["had_error"]
    assert report["pages_processed"] == 0


# ---------- (e) delay en 0 durante tests ----------

def test_delay_disabled_means_no_sleep_calls(monkeypatch):
    base = "https://no-delay-shop.test"
    home_html = "<html><head><title>No Delay Shop</title></head><body><h1>No Delay Shop</h1></body></html>"

    fake_get = _script({
        base: [FakeResponse(home_html)],
        f"{base}/sitemap.xml": [_not_found()],
    })
    monkeypatch.setattr(discovery.requests, "get", fake_get)

    sleep_calls = []
    monkeypatch.setattr(discovery.time, "sleep", lambda s: sleep_calls.append(s))

    discovery.discover_company(base, max_pages=1, max_products=3)

    # DISCOVERY_DELAY_SECONDS esta en 0 (fixture autouse): no debe dormir nunca.
    assert sleep_calls == []


def test_delay_enabled_sleeps_between_requests(monkeypatch):
    base = "https://delayed-shop.test"
    home_html = """
    <html><head><title>Delayed Shop</title></head>
    <body><h1>Delayed Shop</h1><a href="/producto/uno">Producto Uno $ 100</a></body></html>
    """
    product_html = "<html><body><h1>Producto Uno</h1><span class='price'>$ 100</span></body></html>"

    fake_get = _script({
        base: [FakeResponse(home_html)],
        f"{base}/sitemap.xml": [_not_found()],
        "https://delayed-shop.test/producto/uno": [FakeResponse(product_html)],
    })
    monkeypatch.setattr(discovery.requests, "get", fake_get)
    monkeypatch.setattr(discovery, "DISCOVERY_DELAY_SECONDS", 0.01)

    sleep_calls = []
    monkeypatch.setattr(discovery.time, "sleep", lambda s: sleep_calls.append(s))

    discovery.discover_company(base, max_pages=5, max_products=3)

    assert sleep_calls
    assert all(s > 0 for s in sleep_calls)
