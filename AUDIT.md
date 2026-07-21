# AUDIT.md — CompetitorWatch, auditoría de estado real (FASE 0)

**Fecha:** 2026-07-21
**Alcance:** auditoría de solo lectura. No se modificó código de la app, no se corrieron migraciones ni se tocó `app.db` local ni producción/Railway.

**Nota metodológica:** no existe `PLAN.md` en la raíz del repo (se buscó en todo el árbol, solo aparece `README.md`). Esta auditoría sigue los 7 puntos adaptados que me pasaron en la consigna, no una sección literal de un plan maestro que no está en el repo.

**Nota de concurrencia:** `templates/landing.html`, `templates/dashboard.html`, `static/css/app.css` **y `discovery.py`** están modificados sin commitear al momento de esta auditoría (`git status` los marca `modified`, working tree sucio). Hay al menos otro agente editando en paralelo — lo que se audita acá es el estado de esos archivos en el instante en que los leí, puede quedar desactualizado apenas terminen de tocarlos. Caso concreto detectado: mientras auditaba `discovery.py` marcándolo sin soporte de `sitemap.xml` (punto 5), otro proceso le agregó exactamente esa funcionalidad en vivo (`_fetch_sitemap_urls`, `_parse_sitemap_xml`, `_sitemap_candidates`, más un delay de cortesía `DISCOVERY_DELAY_SECONDS` y reintento con backoff en `_fetch_with_courtesy`) — ver aclaración al final del punto 5.

---

## Riesgos críticos (resumen)

1. **Sin backup automático de la base.** Solo existe `/admin/backup` on-demand (GET, protegido por `ADMIN_TOKEN`). Si `ADMIN_TOKEN` no está seteado en Railway, el endpoint queda desactivado y no hay ningún otro mecanismo de respaldo — un deploy sin `DATABASE_URL` conectada borra todo (el propio README lo advierte).
2. **`SECRET_KEY` sin fallback seguro en producción.** Si no está seteada, `config.py` genera una random por proceso: cada restart invalida todas las sesiones activas, y en un despliegue con múltiples workers cada proceso tendría una `SECRET_KEY` distinta (sesiones cruzadas rotas). No hay ningún chequeo que impida arrancar en modo "producción" sin la variable.
3. **Cookie de sesión sin `Secure` ni `SameSite`.** Verificado con test client: la cookie de sesión sale con `HttpOnly` pero sin `Secure` ni `SameSite`. En producción sobre HTTPS (Railway) esto es mitigable, pero no está forzado en código — un downgrade a HTTP o un endpoint mal configurado expondría la cookie.
4. **Cobro real deshabilitado por diseño (fail-closed) y moneda sin decidir.** `MP_PAYMENTS_ENABLED` requiere token no-TEST + flag explícito; hoy no se puede cobrar en serio hasta configurar eso en Railway. Además, USD vs ARS sigue "pendiente de definición comercial" (texto textual del propio README).
5. **Rate limiting en memoria de proceso (`storage_uri="memory://"`).** Si Railway corre más de un worker/dyno, cada uno lleva su propio contador — el límite efectivo se multiplica por la cantidad de procesos y se resetea en cada restart.
6. **Motor de scraping/discovery sin cobertura de test propia** y sin varias capacidades que se esperarían de un producto de competitive intelligence (sitemap, detección de plataforma, promos, diffs entre corridas — ver punto 5).

---

## 1. Tests

**Veredicto: ✅ (parcial — ver hueco de cobertura)**

- `python -m pytest test_app.py -q` → **21 passed** en ~8.4s, sin fallos, sin red (mock de `fetch_value`).
- No existe `test_discovery.py` en el repo (`Glob` no encontró nada) — el punto 5 de la consigna lo pedía como si existiera y no está.
- Cobertura real: `test_app.py` mockea `discover_company` completo en el único test que toca discovery (`test_company_discovery_creates_report_products_and_usage`, línea 154), y mockea `fetch_value` en el fixture (línea 32). Esto significa que **la lógica real de scraping/parsing de `scraper.py` y `discovery.py` (selectores CSS, JSON-LD, heurística de links, extracción de precio) no tiene ningún test que la ejecute de punta a punta**, salvo `test_invalid_css_selector_does_not_500` (línea 308) que sí llama a `scraper.fetch_value` real con un `requests.get` mockeado.

## 2. Registro / login

**Veredicto: ✅ (sólido para lo que cubre, con dos huecos de hardening)**

Validaciones verificadas leyendo `app.py` y corroboradas con un script de test client en el scratchpad (mismo patrón que `test_app.py`, SQLite temporal, sin red, sin tocar `app.db`):

- Email inválido (`"@" not in email or "." not in ...`) → rechazado, `app.py:105-107`. Confirmado: 0 usuarios creados.
- Contraseña `< 8` caracteres → rechazada, `app.py:108-110`. Confirmado.
- Duplicado exacto por `email` → rechazado con mensaje "Ese email ya está registrado.", `app.py:113-115`. Confirmado.
- Duplicado por `email_normalized` (anti-abuso Gmail +tag / puntos) → rechazado, `app.py:117-123`, lógica en `accounts.py:4-25`. Confirmado con `juan.perez+uno@gmail.com` vs `juanperez+dos@gmail.com`.
- El email se guarda en minúsculas (`.strip().lower()`, `app.py:101`) → duplicados con distinto case también quedan bloqueados (confirmado).
- Login: password incorrecta o email inexistente → mismo mensaje genérico "Email o contraseña incorrectos." (`app.py:151-153`), no filtra si el email existe. Bien.
- Logout (`app.py:159-162`) limpia la sesión completa (`session.clear()`) — confirmado que `user_id` desaparece de la sesión.
- Rate limiting: `@limiter.limit("5 per hour")` en signup (`app.py:98`), `@limiter.limit("10 per minute")` en login (`app.py:144`). Backend: `flask_limiter` con `storage_uri="memory://"` (`app.py:49`) — ver riesgo crítico #5.
- CSRF: `CSRFProtect(app)` global (`app.py:48`), formularios de signup/login/dashboard incluyen `csrf_token` (grep confirmó en `templates/login.html`, `templates/signup.html`, `templates/dashboard.html`). Solo el webhook de MP está exento explícitamente (`@csrf.exempt`, `app.py:506`), justificado porque lo llama un servidor externo.
- Sesión: cookie tiene `HttpOnly` pero **no `Secure` ni `SameSite`** (confirmado con script en scratchpad, ver riesgo crítico #3). No hay `SESSION_COOKIE_SECURE`/`SESSION_COOKIE_SAMESITE` seteados en ningún lado (`grep` sobre todo `*.py` sin resultados).

## 3. Base de datos

**Veredicto: ⚠️**

- Esquema en `db.py:82-209` (dual SQLite/Postgres). Modelo de dos niveles: `users` → `competitors` → `products` → `snapshots`, más `usage_events` y `competitor_reports`.
- `init_db()` corre **a nivel de módulo, en cada arranque del proceso** (`app.py:545`, fuera de cualquier `if __name__`), o sea también bajo gunicorn. Usa `CREATE TABLE IF NOT EXISTS` (`db.py:83`, `db.py:151`) — **no altera tablas existentes**: si mañana se necesita agregar una columna a una tabla que ya existe, `init_db()` no la va a crear ni avisar, hace falta una migración manual (`ALTER TABLE`) a mano. El propio README lo reconoce en la sección "Migración de esquema" (README.md:98-116) para el corte anterior, pero no hay ningún mecanismo de migraciones versionadas (Alembic o similar) para el futuro.
- `drop_all_if_empty()` (`db.py:227-244`) es una utilidad de migración de corte único, se niega a borrar si hay datos reales — bien diseñada, pero es manual (hay que invocarla a mano, no corre sola).
- Backup: `/admin/backup` (`app.py:459-473`) — GET, dump completo en JSON de `users, competitors, products, snapshots, usage_events, competitor_reports`. Gate: `if not config.ADMIN_TOKEN or token != config.ADMIN_TOKEN: 403` (`app.py:463`) — fail-closed correcto, `ADMIN_TOKEN` vacío por defecto (`config.py:149`) desactiva el endpoint. **No hay ningún backup automático/programado** — es 100% manual, dependiente de que alguien lo dispare y guarde el JSON afuera. El propio README dice textualmente que sin `DATABASE_URL` cada deploy borra los datos (README.md:123-125).

## 4. Mercado Pago

**Veredicto: ⚠️**

- `billing.py` implementa `create_subscription` (preapproval, línea 22) y `get_subscription_info` (línea 60), consumidos desde `app.py` en `/subscribe/<plan>` (línea 476) y `/webhook/mercadopago` (línea 505).
- **Webhook sin verificación criptográfica de autenticidad**: `mercadopago_webhook` (`app.py:505-542`) toma el `preapproval_id` de query string o body (sin validar firma `x-signature` de Mercado Pago, `grep` sobre `x-signature|hmac` no encontró nada) y **vuelve a consultar el estado real contra la API de MP** (`billing.get_subscription_info`, `billing.py:60-79`) antes de actuar. Esto mitiga el riesgo de spoofing del *contenido* del webhook (un atacante no puede inventar un estado "authorized" solo con el POST), pero sigue sin ser la verificación de firma que Mercado Pago recomienda oficialmente — un atacante que adivine/filtre un `preapproval_id` ajeno podría forzar una re-sincronización (no un cobro falso, pero sí ruido/DoS liviano contra la API de MP).
- Idempotencia: el webhook solo hace `UPDATE ... WHERE mp_preapproval_id = ?` (`app.py:530-541`) — llamarlo N veces con el mismo estado no duplica nada, es una sincronización de estado pura. Bien.
- Falta para cobrar en serio (todo documentado explícitamente en `config.py` y `README.md`):
  - Token productivo: hoy `MP_ACCESS_TOKEN` default es un placeholder (`config.py:33`), y el gate `_token_is_test_or_missing` (`config.py:42-46`) bloquea el checkout mientras sea placeholder o empiece con `TEST-`.
  - `MP_PAYMENTS_ENABLED=true` explícito (`config.py:39-41`), hoy no seteado por defecto.
  - Moneda: `MP_CURRENCY` default `USD` (`config.py:58`), pero README (línea 50-56) dice que la decisión USD vs ARS "queda pendiente de definición comercial antes de cobrar a clientes reales".
- Código muerto menor: `billing.get_subscription_status` (`billing.py:83-85`), comentado como "compat", no lo llama nada (`grep` en todo `*.py` solo encuentra la definición, cero usos).

## 5. Scraper / discovery

**Veredicto: ⚠️**

- `scraper.py`: descarga una URL y extrae texto por selector CSS (`fetch_value`, línea 54). Tiene guard anti-SSRF real (`_assert_public_url`, línea 28: bloquea IPs privadas/loopback/link-local/reservadas/multicast vía resolución DNS) y límite de redirects (`MAX_REDIRECTS = 3`, línea 21).
- `discovery.py`: dado una URL de empresa, baja la home, extrae candidatos de producto por dos vías: **JSON-LD** (`_products_from_json_ld`, línea 134 — busca `<script type="ld+json">` con `@type: Product`) y **heurística de links** por palabras clave + regex de precio (`_candidate_links`, línea 174, `PRODUCT_HINTS`/`NEGATIVE_HINTS`/`PRICE_RE`, líneas 24-55). Después visita hasta `max_pages` de esos candidatos para confirmar título/precio.
- Limitaciones reales confirmadas por lectura de código:
  - **Sin ningún manejo de JS client-side**: usa `requests` + BeautifulSoup, no hay browser headless. Sitios que renderizan productos/precios client-side van a devolver 0 candidatos (el propio docstring de `discovery.py:3-6` lo admite: "Sites that require JavaScript ... still need a browser-based scraper later").
  - Sin manejo específico de anti-bot (no hay retry con backoff, no rota user-agent, un solo `HEADERS` fijo compartido con `scraper.py`).
  - **No hay detección de plataforma (Tienda Nube u otra)**: `grep -i "tiendanube|platform"` sobre todo `*.py` → sin resultados.
  - **No hay parseo de `sitemap.xml`**: `grep -i "sitemap"` → sin resultados. Solo se descubren productos por links en la home.
  - **JSON-LD sí existe** (confirmado arriba), pero es genérico (schema.org `Product`), no específico de ninguna plataforma de e-commerce.
  - **No hay detección de promos**: `grep -i "promo"` → sin resultados.
  - **No hay motor de diffs entre corridas**: cada `/competitors/discover` genera un `competitor_reports` nuevo (`app.py:291-306`) pero nada compara contra el reporte anterior del mismo competidor — ni en `discovery.py` ni en `app.py` ni en el dashboard (`dashboard()` en `app.py:165-209` solo trae el último reporte con `ORDER BY created_at DESC LIMIT 1`, línea 178-181, no hay comparación histórica). Los snapshots de `products` sí acumulan historial de precio por producto individual, pero eso es otra cosa: no hay "qué cambió respecto a la corrida anterior" a nivel de reporte de discovery.

**Actualización en vivo (mismo momento de esta auditoría):** el hallazgo de "sin sitemap.xml" de arriba quedó obsoleto mientras escribía este documento — `git diff discovery.py` muestra que otro agente está agregando soporte de sitemap ahora mismo (funciones `_fetch_sitemap_urls`, `_parse_sitemap_xml`, `_sitemap_candidates`, con fallback al flujo de links existente si el sitemap no trae candidatos), más cortesía de rate-limit propio hacia el sitio del competidor (`DISCOVERY_DELAY_SECONDS`, reintento con backoff en `_fetch_with_courtesy`, sin reintentar en errores 4xx). Es un cambio sin commitear y en progreso: no lo audité en detalle (no verifiqué tests nuevos para esas funciones, ni si `test_discovery.py` fue creado por ese mismo agente después de mi lectura) — hay que re-auditar este archivo una vez que se estabilice. Tienda Nube (detección de plataforma) y promos siguen sin aparecer en el diff visto.

## 6. Código muerto / innecesario

**Veredicto: mixto — ver cada ítem**

| Archivo | Usado desde app.py? | Veredicto | Evidencia |
|---|---|---|---|
| `alerts.py` | Sí, indirecto | ✅ en uso | Lo importa `scheduler.py:12` (`send_price_change_alert`), y `scheduler.py` sí lo importa `app.py:28` y lo arranca en `app.py:549`. |
| `scheduler.py` | Sí | ✅ en uso | `from scheduler import start_scheduler` (`app.py:28`), se llama en `app.py:549`. |
| `bot.py` | No | 🗑️ candidato confirmado | Cero referencias desde `app.py`/`db.py`/`discovery.py`/`scraper.py` (grep). El propio `README.md:166-167` lo dice explícito: *"`bot.py` / `targets.json` son el script standalone original (pre-SaaS), no los usa la app web — quedan como referencia."* Es baja prioridad de limpieza porque ya está documentado como intencional, pero es candidato real a borrar o mover a una carpeta `legacy/` si se quiere reducir superficie. |
| `targets.json` | No | 🗑️ candidato confirmado | Solo lo lee `bot.py:36,121,124`. Mismo caso que arriba. |
| `receipts/` y `review-receipts/` | No | 🗑️ no es del proyecto | No los referencia ningún `.py` del repo (grep sin resultados). Contenido: `receipts.jsonl` con entradas `{"tool":"","signed":false,"note":"no signer configured"}` — son artefactos de alguna herramienta/skill de Claude Code (posiblemente `protect-mcp`), no de CompetitorWatch. Están en `.gitignore` (líneas finales), así que no se commitean. No es "código muerto" de la app, es ruido de tooling en el working dir. |
| `billing.get_subscription_status` | No | 🗑️ candidato menor | Función completa sin ningún caller (grep confirmado), comentario propio dice "compat... pueden pedir" en potencial, no en uso real. |

## 7. Riesgos críticos

Ver resumen al inicio del documento. Puntos adicionales no listados arriba:

- `app.db` local de 36KB versionado en el filesystem de trabajo (no en git, está en `.gitignore`) — no es un riesgo de producción, pero confirma que el desarrollo local corrió contra SQLite real; conviene no confundirlo con el estado de Railway.
- El scheduler (`scheduler.py:84-88`) se arranca a nivel de módulo con guard solo contra el reloader de Flask (`os.getenv("WERKZEUG_RUN_MAIN") != "true"`, `app.py:547-549`) — si en el futuro Railway corre gunicorn con más de 1 worker, cada worker va a arrancar su propio `BackgroundScheduler` y el auto-update diario se va a ejecutar N veces (N = cantidad de workers), duplicando scrapeos y alertas por email a los usuarios de plan Starter. Hoy el `Procfile` (`web: gunicorn app:app`) no fija `-w`, así que por defecto gunicorn corre con 1 worker — el riesgo es latente, no activo, pero va a explotar en cuanto alguien escale el dyno sin revisar esto.
