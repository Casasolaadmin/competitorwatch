"""Utilidades de cuentas: normalización de email para evitar trials duplicados."""


def normalize_email(email: str) -> str:
    """Normaliza un email para detectar cuentas que son 'la misma persona'
    creando trials infinitos con variantes:
      - minúsculas y sin espacios
      - en Gmail: ignora los puntos del usuario y todo lo que sigue a un '+'
        (juan.perez+test@gmail.com  ->  juanperez@gmail.com)
    NO se usa como login (eso sigue siendo el email exacto): solo para la
    verificación anti-abuso. Es deliberadamente conservador para no bloquear
    usuarios legítimos de otros proveedores.
    """
    email = (email or "").strip().lower()
    if "@" not in email:
        return email
    local, _, domain = email.partition("@")
    gmail_domains = {"gmail.com", "googlemail.com"}
    if domain in gmail_domains:
        local = local.split("+", 1)[0].replace(".", "")
        domain = "gmail.com"
    else:
        # Para el resto, solo recorto el +tag (práctica común), sin tocar puntos.
        local = local.split("+", 1)[0]
    return f"{local}@{domain}"
