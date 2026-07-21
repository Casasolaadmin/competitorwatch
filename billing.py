"""Suscripciones recurrentes con Mercado Pago (Preapproval / "suscripciones")."""

import logging
import mercadopago

import config

log = logging.getLogger(__name__)


def _sdk():
    return mercadopago.SDK(config.MP_ACCESS_TOKEN)


def _plan_from_reference(external_reference: str) -> str | None:
    """external_reference tiene el formato 'user_id:plan_key'. Devuelve plan_key."""
    if external_reference and ":" in external_reference:
        return external_reference.split(":", 1)[1]
    return None


def create_subscription(plan: str, user_email: str, external_reference: str) -> dict:
    """Crea una suscripción (preapproval) en Mercado Pago.

    external_reference: se guarda como 'user_id:plan' para reconocer al usuario
    y el plan cuando llegue el webhook.

    Devuelve {"id": preapproval_id, "init_point": url_de_pago}. Guardar el id
    junto al usuario ANTES de redirigirlo, así el webhook solo tiene que
    buscar por ese id cuando confirme el pago.
    """
    plan_cfg = config.PLANS.get(plan)
    if plan_cfg is None:
        raise ValueError(f"Plan desconocido: {plan}")

    # El external_reference lleva el plan para que el webhook sepa qué activar.
    reference = f"{external_reference}:{plan}"

    preapproval_data = {
        "reason": f"CompetitorWatch - Plan {plan_cfg['name']}",
        "external_reference": reference,
        "payer_email": user_email,
        "back_url": f"{config.BASE_URL}/dashboard",
        "auto_recurring": {
            "frequency": 1,
            "frequency_type": "months",
            "transaction_amount": config.plan_charge_amount(plan),
            "currency_id": config.MP_CURRENCY,
        },
        "status": "pending",
    }
    result = _sdk().preapproval().create(preapproval_data)
    response = result["response"]
    if result["status"] not in (200, 201):
        log.error(f"Error creando suscripción MP: {response}")
        raise RuntimeError(f"Mercado Pago rechazó la suscripción: {response}")
    return {"id": response["id"], "init_point": response["init_point"]}


def get_subscription_info(preapproval_id: str) -> dict | None:
    """Consulta una suscripción y devuelve {'status': ..., 'plan': ...}.

    El plan se deriva del external_reference guardado al crear la suscripción,
    con fallback a matchear el monto contra config.PLANS.
    """
    result = _sdk().preapproval().get(preapproval_id)
    if result["status"] != 200:
        log.error(f"Error consultando suscripción {preapproval_id}: {result['response']}")
        return None
    resp = result["response"]
    plan = _plan_from_reference(resp.get("external_reference", ""))
    if plan not in config.PLANS:
        # Fallback: matchear por monto de la suscripción.
        amount = (resp.get("auto_recurring") or {}).get("transaction_amount")
        plan = next(
            (k for k, v in config.PLANS.items() if float(v["price_usd"]) == float(amount or -1)),
            None,
        )
    return {"status": resp.get("status"), "plan": plan}


# Compat: algunas rutas viejas / tests pueden pedir solo el estado.
def get_subscription_status(preapproval_id: str) -> str | None:
    info = get_subscription_info(preapproval_id)
    return info["status"] if info else None
