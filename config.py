import os

# --- Configuración de la app web ---
SECRET_KEY = os.getenv("SECRET_KEY", "cambiar-esto-en-produccion")
BASE_URL = os.getenv("BASE_URL", "http://127.0.0.1:5000")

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
