import os
import secrets
import logging

log = logging.getLogger(__name__)

# --- Configuración de la app web ---
# Si no hay SECRET_KEY en el entorno, se genera una aleatoria por proceso en
# vez de usar un valor fijo conocido. Costo: las sesiones no sobreviven un
# reinicio del proceso sin SECRET_KEY seteada (aceptable en dev, NUNCA en
# producción — ahí la variable de entorno tiene que estar sí o sí).
SECRET_KEY = os.getenv("SECRET_KEY")
if not SECRET_KEY:
    SECRET_KEY = secrets.token_hex(32)
    log.warning(
        "SECRET_KEY no seteada: se generó una aleatoria temporal. "
        "Las sesiones no sobrevivirán un reinicio. Seteá SECRET_KEY en producción."
    )

BASE_URL = os.getenv("BASE_URL", "http://127.0.0.1:5000")

# --- Base de datos ---
# Si DATABASE_URL está seteada (Railway la inyecta al conectar el plugin de
# Postgres), se usa Postgres. Si no, SQLite local en SQLITE_PATH (solo para
# desarrollo — en Railway sin volumen el archivo se borra en cada deploy).
DATABASE_URL = os.getenv("DATABASE_URL", "")
SQLITE_PATH = os.getenv("SQLITE_PATH", "app.db")

# --- Configuración de Mercado Pago ---
# 1. Entrá a https://www.mercadopago.com.ar/developers/panel
# 2. Creá una aplicación, andá a "Credenciales" y copiá el Access Token
#    (usá el de PRUEBA/test mientras desarrollás, el de producción cuando cobres de verdad)
MP_ACCESS_TOKEN = os.getenv("MP_ACCESS_TOKEN", "PEGA_TU_ACCESS_TOKEN_ACA")

# Precios de los planes pagos (en la moneda de tu cuenta MP, ej ARS o USD)
PLAN_PRICES = {
    "pro": 49.0,
    "business": 149.0,
}

# --- Backup administrativo ---
# Vacío por defecto = el endpoint /admin/backup queda desactivado (fail closed).
ADMIN_TOKEN = os.getenv("ADMIN_TOKEN", "")

# --- Configuración de email (Resend) ---
# 1. Creá cuenta gratis en https://resend.com
# 2. API Keys → Create API Key → copiá el valor (empieza con "re_")
# 3. Verificá un dominio propio, o usá el remitente de prueba "onboarding@resend.dev"
RESEND_API_KEY = os.getenv("RESEND_API_KEY", "PEGA_TU_RESEND_KEY_ACA")
ALERT_FROM_EMAIL = os.getenv("ALERT_FROM_EMAIL", "onboarding@resend.dev")

# --- Configuración de Telegram ---
# 1. Hablá con @BotFather en Telegram, creá un bot con /newbot
# 2. Te da un TOKEN, pegalo acá (o mejor, seteá la variable de entorno)
TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN", "PEGA_TU_TOKEN_ACA")

# 3. Para conseguir tu CHAT_ID: hablale a tu bot, después visitá
#    https://api.telegram.org/bot<TU_TOKEN>/getUpdates
#    y buscá "chat":{"id": ...}
CHAT_ID = os.getenv("CHAT_ID", "PEGA_TU_CHAT_ID_ACA")
