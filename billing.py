"""Suscripciones recurrentes con Mercado Pago (Preapproval / "suscripciones")."""

import logging
import mercadopago

import config

log = logging.getLogger(__name__)


def _sdk():
    return mercadopago.SDK(config.MP_ACCESS_TOKEN)


def create_subscription(plan: str, user_email: str, external_reference: str) -> dict:
    """Crea una suscripción (preapproval) en Mercado Pago.

    external_reference: identificador propio (ej: user_id) para reconocer al
    usuario cuando llegue el webhook de confirmación.

    Devuelve {"id": preapproval_id, "init_point": url_de_pago}. Guardar el id
    junto al usuario ANTES de redirigirlo, así el webhook solo tiene que
    buscar por ese id cuando confirme el pago.
    """
    amount = config.PLAN_PRICES.get(plan)
    if amount is None:
        raise ValueError(f"Plan desconocido: {plan}")

    preapproval_data = {
        "reason": f"CompetitorWatch - Plan {plan.capitalize()}",
        "external_reference": external_reference,
        "payer_email": user_email,
        "back_url": f"{config.BASE_URL}/dashboard",
        "auto_recurring": {
            "frequency": 1,
            "frequency_type": "months",
            "transaction_amount": amount,
            "currency_id": "ARS",
        },
        "status": "pending",
    }
    result = _sdk().preapproval().create(preapproval_data)
    response = result["response"]
    if result["status"] not in (200, 201):
        log.error(f"Error creando suscripción MP: {response}")
        raise RuntimeError(f"Mercado Pago rechazó la suscripción: {response}")
    return {"id": response["id"], "init_point": response["init_point"]}


def get_subscription_status(preapproval_id: str) -> str | None:
    """Consulta el estado actual de una suscripción (pending/authorized/cancelled)."""
    result = _sdk().preapproval().get(preapproval_id)
    if result["status"] != 200:
        log.error(f"Error consultando suscripción {preapproval_id}: {result['response']}")
        return None
    return result["response"]["status"]
