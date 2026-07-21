"""Motor de scraping compartido: descarga una URL y extrae el texto de un selector CSS."""

import ipaddress
import logging
import socket
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

log = logging.getLogger(__name__)

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    )
}

MAX_REDIRECTS = 3


class UnsafeURLError(Exception):
    pass


def _assert_public_url(url: str):
    """Bloquea localhost, redes privadas y metadatos de infraestructura para
    evitar que un usuario use el scraper como proxy hacia la red interna
    (SSRF)."""
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise UnsafeURLError(f"Esquema no permitido: {parsed.scheme}")
    hostname = parsed.hostname
    if not hostname:
        raise UnsafeURLError("URL sin host")
    try:
        addrs = {info[4][0] for info in socket.getaddrinfo(hostname, None)}
    except socket.gaierror as e:
        raise UnsafeURLError(f"No se pudo resolver el host: {e}")
    for addr in addrs:
        ip = ipaddress.ip_address(addr)
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_reserved
            or ip.is_multicast
        ):
            raise UnsafeURLError(f"IP no permitida: {addr}")


def fetch_value(url: str, selector: str) -> str | None:
    try:
        for _ in range(MAX_REDIRECTS + 1):
            _assert_public_url(url)
            resp = requests.get(
                url, headers=HEADERS, timeout=15, allow_redirects=False
            )
            if resp.is_redirect or resp.is_permanent_redirect:
                next_url = resp.headers.get("Location")
                if not next_url:
                    break
                url = urljoin(url, next_url)
                continue
            resp.raise_for_status()
            soup = BeautifulSoup(resp.text, "html.parser")
            try:
                el = soup.select_one(selector)
            except Exception as e:
                log.warning(f"Selector inválido '{selector}' para {url}: {e}")
                return None
            if el is None:
                log.warning(f"Selector '{selector}' no encontrado en {url}")
                return None
            return el.get_text(strip=True)
        log.error(f"Demasiadas redirecciones para {url}")
        return None
    except UnsafeURLError as e:
        log.error(f"URL bloqueada por seguridad: {e}")
        return None
    except requests.RequestException as e:
        log.error(f"Error al hacer fetch de {url}: {e}")
        return None
