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

# El checkout queda fail-closed hasta que se habilite de forma explícita y la
# credencial deje de ser TEST. Así la UI no ofrece un pago que terminaría en
# el sandbox de Mercado Pago. En producción: token real +
# MP_PAYMENTS_ENABLED=true, después de definir la moneda comercial.
_payments_requested = os.getenv("MP_PAYMENTS_ENABLED", "false").strip().lower() in {
    "1", "true", "yes", "on"
}
_token_is_test_or_missing = (
    not MP_ACCESS_TOKEN
    or MP_ACCESS_TOKEN == "PEGA_TU_ACCESS_TOKEN_ACA"
    or MP_ACCESS_TOKEN.upper().startswith("TEST-")
)
MP_PAYMENTS_ENABLED = _payments_requested and not _token_is_test_or_missing
if _payments_requested and _token_is_test_or_missing:
    log.warning(
        "MP_PAYMENTS_ENABLED fue solicitado, pero MP_ACCESS_TOKEN sigue siendo "
        "TEST o no está configurado. Checkout deshabilitado."
    )

# Moneda con la que Mercado Pago cobra la suscripción. Los precios de los
# planes están expresados en USD (price_usd). Si tu cuenta de MP cobra en ARS,
# seteá MP_CURRENCY=ARS y ajustá price_usd al monto en pesos que quieras cobrar
# (MP no convierte USD->ARS solo). Ver README, sección "Moneda".
MP_CURRENCY = os.getenv("MP_CURRENCY", "USD")

# Precio en pesos para cobrar Starter con una cuenta de MP Argentina.
# Obligatorio si MP_CURRENCY=ARS: MP no convierte USD->ARS, así que el monto
# en pesos se fija acá (ajustable sin deploy, solo cambiando la variable).
MP_STARTER_PRICE_ARS = float(os.getenv("MP_STARTER_PRICE_ARS", "0") or "0")


def plan_charge_amount(plan_key: str) -> float:
    """Monto que se le pasa a Mercado Pago (en MP_CURRENCY) para un plan.

    Con USD usa el price_usd del plan. Con ARS exige el precio en pesos
    definido por variable de entorno; si falta, corta con error claro en vez
    de cobrar 9 pesos por accidente."""
    plan = PLANS[plan_key]
    if MP_CURRENCY.strip().upper() == "ARS":
        amount = {"starter": MP_STARTER_PRICE_ARS}.get(plan_key, 0.0)
        if amount <= 0:
            raise RuntimeError(
                "MP_CURRENCY=ARS requiere setear MP_STARTER_PRICE_ARS "
                "(monto mensual en pesos) para poder cobrar."
            )
        return amount
    return float(plan["price_usd"])

# --- Planes, precios y límites (FUENTE ÚNICA) ---
# Todos los límites del producto se leen de acá. No repetir números sueltos
# en el resto del código: si un límite cambia, cambia solo en este diccionario.
#
# Campos por plan:
#   name                   -> nombre visible
#   price_usd              -> precio mensual en USD (0 = gratis)
#   purchasable            -> True si se puede suscribir hoy (los futuros van en False)
#   max_competitors        -> tope de competidores (negocios)
#   max_products           -> tope de productos monitoreados (páginas), en total
#   max_analyses_per_month -> tope de scrapeos manuales por mes calendario, se
#                             renueva el día 1 de cada mes (None = sin tope).
#                             max_analyses_total queda como alias con el mismo
#                             valor, solo por compatibilidad con templates que
#                             todavía lo referencian (ver nota de coordinación).
#   daily_auto_update      -> si el scheduler lo actualiza automáticamente 1 vez/día
#   monthly_pdf            -> reportes PDF por mes (la generación puede estar off)
PLANS = {
    "free": {
        "name": "Gratis",
        "price_usd": 0,
        "purchasable": False,
        "max_competitors": 1,
        "max_products": 3,
        "max_analyses_per_month": 3,
        "max_analyses_total": 3,  # alias de compatibilidad, mismo valor
        "daily_auto_update": False,
        "monthly_pdf": 0,
    },
    "starter": {
        "name": "Starter",
        "price_usd": 9,
        "purchasable": MP_PAYMENTS_ENABLED,
        "max_competitors": 5,
        "max_products": 25,
        "max_analyses_per_month": 50,
        "max_analyses_total": 50,  # alias de compatibilidad, mismo valor
        "daily_auto_update": True,
        "monthly_pdf": 4,
    },
    # --- Planes futuros: estructura lista, NO activos (purchasable=False) ---
    "growth": {
        "name": "Growth",
        "price_usd": 29,
        "purchasable": False,
        "max_competitors": 15,
        "max_products": 100,
        "max_analyses_per_month": None,
        "max_analyses_total": None,  # alias de compatibilidad, mismo valor
        "daily_auto_update": True,
        "monthly_pdf": 15,
    },
    "pro": {
        "name": "Pro",
        "price_usd": 49,
        "purchasable": False,
        "max_competitors": 40,
        "max_products": 300,
        "max_analyses_per_month": None,
        "max_analyses_total": None,  # alias de compatibilidad, mismo valor
        "daily_auto_update": True,
        "monthly_pdf": 50,
    },
}

DEFAULT_PLAN = "free"


def get_plan(plan_key: str) -> dict:
    """Devuelve la config del plan; cae a DEFAULT_PLAN si el valor es desconocido."""
    return PLANS.get(plan_key, PLANS[DEFAULT_PLAN])


def purchasable_plans() -> dict:
    """Planes que se pueden comprar hoy (para /subscribe y la landing)."""
    return {k: v for k, v in PLANS.items() if v["purchasable"]}


def billable_plans() -> dict:
    """Planes pagos conocidos que pueden activarse desde un webhook válido.

    Es distinto de ``purchasable_plans``: apagar nuevos checkouts no debe
    impedir acreditar una suscripción que Mercado Pago ya autorizó/cobró.
    """
    return {k: v for k, v in PLANS.items() if v["price_usd"] > 0}

# --- Costo de infraestructura (para estimar costo por usuario y márgenes) ---
# Valores aproximados, editables. Ver README para el cálculo de unit economics.
COST_PER_ANALYSIS_USD = float(os.getenv("COST_PER_ANALYSIS_USD", "0.0002"))

# Discovery por URL de empresa. El limite real lo corta el plan del usuario;
# esto solo evita que una corrida intente abrir demasiadas paginas.
DISCOVERY_MAX_PAGES = int(os.getenv("DISCOVERY_MAX_PAGES", "3"))
DISCOVERY_MAX_PRODUCTS = int(os.getenv("DISCOVERY_MAX_PRODUCTS", "5"))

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
