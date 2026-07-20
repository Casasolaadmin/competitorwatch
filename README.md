# Price/Stock Tracker Bot

Bot que monitorea páginas web (precios, stock, disponibilidad) y avisa por
Telegram cuando algo cambia. Listo para ofrecer como servicio freelance.

## Setup rápido (5 minutos)

```bash
pip install -r requirements.txt
```

1. Creá un bot en Telegram hablando con **@BotFather** → `/newbot` → copiá el token.
2. Mandale un mensaje a tu bot nuevo (cualquier cosa).
3. Conseguí tu `chat_id` visitando en el navegador:
   `https://api.telegram.org/bot<TU_TOKEN>/getUpdates`
   y buscando `"chat":{"id": ...}`
4. Seteá las variables de entorno (o editá `config.py` directamente):
   ```bash
   export TELEGRAM_TOKEN="123456:ABC-tu-token"
   export CHAT_ID="123456789"
   ```
5. Editá `targets.json` con las URLs y selectores CSS que querés trackear.
6. Corré:
   ```bash
   python bot.py
   ```

## Cómo encontrar el selector CSS de un producto

1. Abrí la página del producto en Chrome.
2. Clic derecho sobre el precio/stock → "Inspeccionar".
3. En el HTML resaltado, copiá la clase CSS más específica (ej: `.price-tag`, `#stock-info`).
4. Pegala en `selector` dentro de `targets.json`.

## Cómo venderlo como servicio (Workana / Upwork)

**Pitch sugerido:**
> Armo bots personalizados que monitorean precios, stock o disponibilidad
> de cualquier página web y te avisan al instante por Telegram/WhatsApp
> cuando cambian. Ideal para: revendedores, compradores de sneakers/tech
> en drops limitados, dropshippers, o cualquiera que quiera "vigilar"
> un producto sin revisar manualmente.

**Precio sugerido por proyecto:** USD 30-80 según complejidad (más caro si
son varios sitios, requiere login, o manejo de anti-bot).

**Upsells:**
- Deploy 24/7 en un servidor (Railway/Render, gratis o low-cost) — vendible aparte
- Dashboard web simple para ver el historial
- Soporte para múltiples usuarios (multi-tenant)
- Integración con WhatsApp en vez de Telegram

## Notas técnicas

- Algunos sitios (MercadoLibre, Amazon) cambian su HTML seguido — el selector
  puede necesitar ajuste cada tanto.
- Para sitios con protección anti-bot fuerte (Cloudflare, etc.) puede hacer
  falta `selenium` o `playwright` en vez de `requests` — avisale al cliente
  que eso es un proyecto más grande.
- Este bot corre en loop infinito con `while True` — para producción real,
  conviene un cron job o un servicio administrado (systemd, Docker, Railway).
