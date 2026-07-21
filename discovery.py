"""Company URL discovery.

This is intentionally conservative: it reads public HTML, extracts likely
product pages, samples a few of them, and returns an explainable report. Sites
that require JavaScript or block bots still need a browser-based scraper later.
"""

from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass
from urllib.parse import urljoin, urlparse, urlunparse

import requests
from bs4 import BeautifulSoup

from scraper import HEADERS, MAX_REDIRECTS, UnsafeURLError, _assert_public_url

log = logging.getLogger(__name__)

PRODUCT_HINTS = (
    "product",
    "products",
    "producto",
    "productos",
    "shop",
    "tienda",
    "catalog",
    "catalogo",
    "collection",
    "collections",
    "item",
    "sku",
)
NEGATIVE_HINTS = (
    "blog",
    "contact",
    "contacto",
    "about",
    "nosotros",
    "login",
    "signup",
    "cart",
    "carrito",
    "checkout",
    "privacy",
    "terms",
)
PRICE_RE = re.compile(
    r"(?:(?:USD|US\$|ARS|\$)\s?\d[\d.,]*|\d[\d.,]*\s?(?:USD|ARS))",
    re.IGNORECASE,
)
PRICE_SELECTORS = (
    "[itemprop='price']",
    "[class*='price' i]",
    "[class*='precio' i]",
    "[data-price]",
    ".amount",
)
REQUEST_TIMEOUT_SECONDS = 8


@dataclass
class PageFetch:
    url: str
    html: str
    status_code: int
    elapsed_ms: int


def _clean_text(value: str | None, max_len: int = 160) -> str:
    text = " ".join((value or "").split())
    return text[:max_len].strip()


def _canonical_url(url: str) -> str:
    parsed = urlparse(url)
    path = parsed.path.rstrip("/") or "/"
    return urlunparse((parsed.scheme, parsed.netloc.lower(), path, "", "", ""))


def _same_site(url: str, base_url: str) -> bool:
    return urlparse(url).netloc.lower() == urlparse(base_url).netloc.lower()


def _fetch_page(url: str) -> PageFetch:
    started = time.monotonic()
    for _ in range(MAX_REDIRECTS + 1):
        _assert_public_url(url)
        resp = requests.get(
            url, headers=HEADERS, timeout=REQUEST_TIMEOUT_SECONDS, allow_redirects=False
        )
        if resp.is_redirect or resp.is_permanent_redirect:
            next_url = resp.headers.get("Location")
            if not next_url:
                break
            url = urljoin(url, next_url)
            continue
        resp.raise_for_status()
        return PageFetch(
            url=url,
            html=resp.text,
            status_code=resp.status_code,
            elapsed_ms=int((time.monotonic() - started) * 1000),
        )
    raise requests.TooManyRedirects(f"Too many redirects for {url}")


def _title_for(soup: BeautifulSoup, fallback: str) -> str:
    h1 = soup.find("h1")
    title = _clean_text(h1.get_text(" ", strip=True) if h1 else "")
    if title:
        return title
    if soup.title:
        title = _clean_text(soup.title.get_text(" ", strip=True))
    return title or fallback


def _find_price(soup: BeautifulSoup) -> tuple[str | None, str]:
    for selector in PRICE_SELECTORS:
        el = soup.select_one(selector)
        if not el:
            continue
        text = _clean_text(el.get_text(" ", strip=True), 60)
        if PRICE_RE.search(text):
            return text, selector
    match = PRICE_RE.search(soup.get_text(" ", strip=True))
    return (match.group(0), "body") if match else (None, "body")


def _products_from_json_ld(soup: BeautifulSoup, base_url: str) -> list[dict]:
    products: list[dict] = []
    for script in soup.find_all("script", type=lambda v: v and "ld+json" in v):
        try:
            payload = json.loads(script.string or "")
        except json.JSONDecodeError:
            continue
        nodes = payload if isinstance(payload, list) else [payload]
        for node in nodes:
            graph = node.get("@graph") if isinstance(node, dict) else None
            if isinstance(graph, list):
                nodes.extend(graph)
            if not isinstance(node, dict):
                continue
            node_type = node.get("@type")
            if isinstance(node_type, list):
                is_product = any(str(t).lower() == "product" for t in node_type)
            else:
                is_product = str(node_type).lower() == "product"
            if not is_product:
                continue
            name = _clean_text(node.get("name"), 120)
            url = node.get("url") or base_url
            offers = node.get("offers") or {}
            if isinstance(offers, list):
                offers = offers[0] if offers else {}
            price = offers.get("price") if isinstance(offers, dict) else None
            products.append(
                {
                    "name": name or "Producto destacado",
                    "url": urljoin(base_url, str(url)),
                    "price": str(price) if price else None,
                    "selector": "body",
                    "score": 9,
                    "source": "schema",
                }
            )
    return products


def _candidate_links(soup: BeautifulSoup, base_url: str) -> list[dict]:
    candidates: dict[str, dict] = {}
    for a in soup.find_all("a", href=True):
        absolute = _canonical_url(urljoin(base_url, a["href"]))
        if not _same_site(absolute, base_url):
            continue
        text = _clean_text(a.get_text(" ", strip=True), 120)
        haystack = f"{absolute} {text}".lower()
        if any(hint in haystack for hint in NEGATIVE_HINTS):
            continue
        score = sum(2 for hint in PRODUCT_HINTS if hint in haystack)
        if PRICE_RE.search(text):
            score += 3
        if len(text) >= 8:
            score += 1
        if score <= 0:
            continue
        current = candidates.get(absolute)
        if not current or score > current["score"]:
            candidates[absolute] = {
                "name": text or "Producto candidato",
                "url": absolute,
                "price": None,
                "selector": "body",
                "score": score,
                "source": "link",
            }
    return sorted(candidates.values(), key=lambda p: (-p["score"], p["url"]))


def _weaknesses(
    soup: BeautifulSoup,
    page: PageFetch | None,
    products: list[dict],
    pages_attempted: int,
    error: str | None,
) -> list[str]:
    weaknesses: list[str] = []
    if error:
        weaknesses.append("El sitio no respondio de forma confiable al fetch HTML.")
    if page and page.elapsed_ms > 3000:
        weaknesses.append("La home tardo mas de 3 segundos en responder.")
    if not soup.find("meta", attrs={"name": "description"}):
        weaknesses.append("No se detecto meta description clara en la home.")
    if not soup.find("script", type=lambda v: v and "ld+json" in v):
        weaknesses.append("No se detecto schema structured data de productos.")
    priced = [p for p in products if p.get("price")]
    if products and len(priced) < max(1, len(products) // 3):
        weaknesses.append("Pocos productos muestran precio en el HTML inicial.")
    if pages_attempted <= 1 and not products:
        weaknesses.append("No aparecieron enlaces de producto obvios desde la home.")
    if not weaknesses:
        weaknesses.append("Sin debilidades fuertes detectadas en el HTML publico inicial.")
    return weaknesses[:5]


def discover_company(url: str, max_pages: int = 5, max_products: int = 6) -> dict:
    pages_processed = 0
    started = time.monotonic()
    error = None
    home_page = None
    soup = BeautifulSoup("", "html.parser")
    products: list[dict] = []

    try:
        home_page = _fetch_page(url)
        pages_processed += 1
        soup = BeautifulSoup(home_page.html, "html.parser")
        products.extend(_products_from_json_ld(soup, home_page.url))
        products.extend(_candidate_links(soup, home_page.url))
    except (UnsafeURLError, requests.RequestException, ValueError) as exc:
        error = str(exc)
        log.warning("Discovery failed for %s: %s", url, exc)

    seen: set[str] = set()
    unique_products: list[dict] = []
    for product in products:
        product["url"] = _canonical_url(product["url"])
        if product["url"] in seen:
            continue
        seen.add(product["url"])
        unique_products.append(product)

    sampled: list[dict] = []
    for product in unique_products[:max_products]:
        if pages_processed >= max_pages:
            sampled.append(product)
            continue
        try:
            page = _fetch_page(product["url"])
            pages_processed += 1
            product_soup = BeautifulSoup(page.html, "html.parser")
            product["name"] = _title_for(product_soup, product["name"])
            price, selector = _find_price(product_soup)
            product["price"] = price or product.get("price")
            product["selector"] = selector
            product["score"] = product.get("score", 1) + (4 if product["price"] else 0)
        except (UnsafeURLError, requests.RequestException, ValueError) as exc:
            product["note"] = f"No se pudo abrir la pagina: {exc}"
        sampled.append(product)

    ranked = sorted(sampled, key=lambda p: (-p.get("score", 0), p["url"]))[:max_products]
    company_name = _title_for(soup, urlparse(url).netloc) if home_page else urlparse(url).netloc
    return {
        "company_name": company_name,
        "final_url": home_page.url if home_page else url,
        "products": ranked,
        "weaknesses": _weaknesses(soup, home_page, ranked, pages_processed, error),
        "pages_processed": pages_processed,
        "duration_ms": int((time.monotonic() - started) * 1000),
        "had_error": bool(error),
        "error": error,
    }
