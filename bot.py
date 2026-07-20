"""
Price/Stock Tracker Bot
------------------------
Monitorea una o más URLs, extrae un dato (precio, stock, texto) usando un
selector CSS, y avisa por Telegram cuando cambia.

Uso:
  1. Configurá TELEGRAM_TOKEN y CHAT_ID en config.py (o variables de entorno)
  2. Agregá los productos a trackear en targets.json
  3. Corré: python bot.py

Cada target define:
  - name: nombre descriptivo
  - url: página a scrapear
  - selector: selector CSS del elemento con el dato (precio, stock, etc)
  - check_interval: segundos entre chequeos (default 300 = 5 min)
"""

import json
import time
import logging
import requests
from bs4 import BeautifulSoup
from pathlib import Path
from datetime import datetime

import config

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s"
)
log = logging.getLogger(__name__)

STATE_FILE = Path("state.json")
TARGETS_FILE = Path("targets.json")

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    )
}


def load_json(path, default):
    if path.exists():
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    return default


def save_json(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def fetch_value(url: str, selector: str) -> str | None:
    """Descarga la página y extrae el texto del selector CSS dado."""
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


def send_telegram_message(text: str):
    """Envía un mensaje al chat configurado usando la API HTTP de Telegram
    (no depende de la librería python-telegram-bot, así evitamos problemas
    de instalación)."""
    url = f"https://api.telegram.org/bot{config.TELEGRAM_TOKEN}/sendMessage"
    payload = {"chat_id": config.CHAT_ID, "text": text, "parse_mode": "HTML"}
    try:
        r = requests.post(url, data=payload, timeout=10)
        r.raise_for_status()
    except requests.RequestException as e:
        log.error(f"Error enviando mensaje a Telegram: {e}")


def check_target(target: dict, state: dict) -> dict:
    name = target["name"]
    url = target["url"]
    selector = target["selector"]

    current_value = fetch_value(url, selector)
    if current_value is None:
        return state

    previous_value = state.get(name, {}).get("value")

    if previous_value is None:
        log.info(f"[{name}] primer chequeo -> valor inicial: {current_value}")
    elif previous_value != current_value:
        log.info(f"[{name}] CAMBIO DETECTADO: '{previous_value}' -> '{current_value}'")
        send_telegram_message(
            f"🔔 <b>{name}</b> cambió\n\n"
            f"Antes: {previous_value}\n"
            f"Ahora: {current_value}\n\n"
            f"{url}"
        )
    else:
        log.info(f"[{name}] sin cambios ({current_value})")

    state[name] = {
        "value": current_value,
        "last_checked": datetime.now().isoformat(),
        "url": url,
    }
    return state


def main():
    targets = load_json(TARGETS_FILE, [])
    if not targets:
        log.error(
            "No hay targets configurados. Editá targets.json con al menos "
            "un producto a trackear."
        )
        return

    state = load_json(STATE_FILE, {})

    log.info(f"Iniciando monitoreo de {len(targets)} target(s)...")
    send_telegram_message(f"✅ Bot iniciado. Monitoreando {len(targets)} producto(s).")

    while True:
        for target in targets:
            state = check_target(target, state)
            save_json(STATE_FILE, state)
            time.sleep(2)  # pequeño delay entre requests para no saturar

        interval = min((t.get("check_interval", 300) for t in targets), default=300)
        log.info(f"Ciclo completo. Durmiendo {interval}s...")
        time.sleep(interval)


if __name__ == "__main__":
    main()
