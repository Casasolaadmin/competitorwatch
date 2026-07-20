"""Envío de alertas por email cuando cambia el precio de un competidor."""

import logging
import resend

import config

log = logging.getLogger(__name__)


def send_price_change_alert(to_email: str, competitor_name: str, url: str, old_value: str, new_value: str):
    resend.api_key = config.RESEND_API_KEY
    try:
        resend.Emails.send({
            "from": config.ALERT_FROM_EMAIL,
            "to": to_email,
            "subject": f"🔔 {competitor_name} cambió de precio",
            "html": (
                f"<p><strong>{competitor_name}</strong> cambió:</p>"
                f"<p>Antes: {old_value}<br>Ahora: {new_value}</p>"
                f'<p><a href="{url}">{url}</a></p>'
            ),
        })
    except Exception as e:
        log.error(f"Error enviando alerta a {to_email}: {e}")
