"""Motor de scraping compartido: descarga una URL y extrae el texto de un selector CSS."""

import logging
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


def fetch_value(url: str, selector: str) -> str | None:
    try:
        resp = requests.get(url, headers=HEADERS, timeout=15)
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "html.parser")
        el = soup.select_one(selector)
        if el is None:
            log.warning(f"Selector '{selector}' no encontrado en {url}")
            return None
        return el.get_text(strip=True)
    except requests.RequestException as e:
        log.error(f"Error al hacer fetch de {url}: {e}")
        return None
