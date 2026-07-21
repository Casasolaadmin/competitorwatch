# CompetitorWatch

SaaS que vigila las pricing pages de tus competidores y guarda un historial
de cambios. Multi-usuario, con suscripción paga vía Mercado Pago.

Producción: https://competitorwatch-production.up.railway.app

## Modelo de datos

Dos niveles: **competidor** (negocio) → **productos** (páginas monitoreadas).
El historial de precios (`snapshots`) cuelga de cada producto. `usage_events`
registra el consumo por usuario (análisis, auto-updates, PDFs) para métricas y
para hacer cumplir los límites del plan.

## Planes y límites

Definidos **solo** en `config.PLANS` (fuente única, no hay números repetidos):

| Plan | Precio | Competidores | Productos | Análisis | Auto-update | PDF/mes | Activo |
|---|---|---|---|---|---|---|---|
| Gratis | $0 | 1 | 3 | 3 (total) | no | 0 | sí |
| Starter | USD 9/mes | 5 | 25 | sin tope | diario | 4 | condicional |
| Growth | $29/mes | 15 | 100 | sin tope | diario | 15 | **no** (futuro) |
| Pro | $49/mes | 40 | 300 | sin tope | diario | 50 | **no** (futuro) |

Los límites se validan en **backend** (`plan_limits.py`), no solo en la UI.
Starter solo queda comprable con `MP_PAYMENTS_ENABLED=true` y una credencial
que no sea TEST; `/subscribe` falla cerrado en cualquier otro caso. Growth y
Pro tienen `purchasable: False`. La generación de PDF está deshabilitada
(botón "próximamente"), pero el cupo mensual ya se cuenta.
Los webhooks de suscripciones pagas ya existentes se siguen acreditando aunque
se apague el gate de nuevos checkouts, para no cobrar y dejar al usuario en Gratis.

## Arquitectura

- **Flask** (`app.py`) — rutas web, sesiones, formularios, validación de límites.
- **`config.py`** — **fuente única** de planes, precios y límites.
- **`plan_limits.py`** — registro de consumo y validaciones de límite por plan.
- **`accounts.py`** — normalización de email (anti trials duplicados).
- **`db.py`** — capa de base de datos: usa **Postgres** si hay `DATABASE_URL`,
  si no cae a **SQLite** local (solo para desarrollo).
- **`scraper.py`** — descarga una URL y extrae un valor por selector CSS.
  Incluye guard anti-SSRF (bloquea localhost/IPs privadas).
- **`scheduler.py`** — actualización automática **1 vez por día**, solo para
  productos de usuarios cuyo plan incluye `daily_auto_update`. Dispara alertas
  por email en cambios de precio.
- **`billing.py`** — suscripciones recurrentes con Mercado Pago (Preapproval API).
- **`alerts.py`** — envío de emails vía Resend.

## Moneda (importante)

Los precios de los planes están en **USD** (`price_usd`). `MP_CURRENCY` define
la moneda con que Mercado Pago cobra (default `USD`). Si tu cuenta de MP cobra
en ARS, seteá `MP_CURRENCY=ARS` y ajustá `price_usd` al monto en pesos que
quieras cobrar — MP no convierte USD→ARS automáticamente. Este punto queda
pendiente de definición comercial antes de cobrar a clientes reales.

## Desarrollo local

```bash
pip install -r requirements.txt
python app.py
```

Sin `DATABASE_URL` seteada, usa SQLite (`app.db`, se crea solo). Sin
`SECRET_KEY` seteada, genera una aleatoria por proceso (las sesiones no
sobreviven un reinicio — normal en dev, **nunca aceptable en producción**).

## Variables de entorno

| Variable | Requerida | Descripción |
|---|---|---|
| `SECRET_KEY` | Sí (prod) | Clave de sesión Flask. Sin ella, sesiones falsificables/efímeras. |
| `DATABASE_URL` | Sí (prod) | Conexión Postgres. Railway la inyecta al referenciar `${{Postgres.DATABASE_URL}}`. |
| `BASE_URL` | Sí (prod) | URL pública de la app (usada en el `back_url` de Mercado Pago). |
| `MP_ACCESS_TOKEN` | Sí (prod) | Access Token de Mercado Pago (test o producción). |
| `MP_PAYMENTS_ENABLED` | Sí para cobrar | `true` habilita Starter solo si el token no es TEST. Default `false`. |
| `MP_CURRENCY` | No | Moneda de cobro en MP. Default `USD`. Ver sección "Moneda". |
| `ADMIN_TOKEN` | Sí (prod) | Protege `/admin/backup`. Vacío = endpoint desactivado. |
| `COST_PER_ANALYSIS_USD` | No | Costo estimado por análisis, para métricas. Default `0.0002`. |
| `RESEND_API_KEY` | No | Envío de alertas por email (planes pagos). |
| `ALERT_FROM_EMAIL` | No | Remitente de las alertas. Default: `onboarding@resend.dev`. |
| `SQLITE_PATH` | No | Solo dev. Default: `app.db`. |

## Pruebas

```bash
pip install -r requirements.txt
python -m pytest test_app.py -v
```

Corren contra un SQLite temporal, no tocan Postgres ni producción. Cubren:
signup, plan free por defecto, límites de análisis/competidores/productos por
plan, activación y cancelación de suscripción vía webhook, evasión de límites
(gmail +tag, requests directos), aislamiento entre usuarios y protección del
endpoint de backup.

## Migración de esquema (etapa Starter)

Esta etapa cambia el modelo a dos niveles (competidor → productos) y agrega
`usage_events` + columnas nuevas en `users`. Como la base de prod está vacía,
la migración es un corte limpio:

1. `db.drop_all_if_empty()` borra las tablas viejas **solo si están vacías**
   (se niega si hay datos reales) y `init_db()` recrea el esquema nuevo.
2. Correr una vez contra Postgres antes/durante el cutover:
   `python -c "import db; print('migrado' if db.drop_all_if_empty() else 'HAY DATOS, abortado'); db.init_db()"`
3. Si hay datos reales, `drop_all_if_empty()` devuelve `False` y no toca nada:
   en ese caso hay que escribir una migración de transformación (ALTER + copia)
   en vez del corte limpio.

**Rollback de esta etapa**: `git revert` del merge, redeploy del commit previo.
El esquema nuevo es un superconjunto compatible con el viejo salvo `snapshots`
(pasa de `competitor_id` a `product_id`); como no hay datos productivos, el
rollback no pierde nada. Si ya hubiera datos, exportar con `/admin/backup`
antes de revertir.

## Despliegue (Railway)

1. Push a `main` → Railway redeploya solo (`Procfile`: `gunicorn app:app`).
2. Variables de entorno se cargan en el servicio `competitorwatch` (pestaña
   Variables), no en el código.
3. **Importante**: sin `DATABASE_URL` apuntando a Postgres, cada deploy
   borra los datos (el filesystem del contenedor es efímero). Confirmá que
   el servicio de Postgres esté conectado antes de cualquier deploy.

## Migración SQLite → Postgres (ya ejecutada, procedimiento documentado)

1. Provisionar el plugin Postgres en el proyecto de Railway (un solo, no
   duplicar — cada instancia se cobra aparte).
2. Referenciar `DATABASE_URL=${{Postgres.DATABASE_URL}}` en el servicio de
   la app (variable, no hardcodear).
3. `db.py` detecta `DATABASE_URL` y usa Postgres automáticamente — no hace
   falta tocar el resto del código.
4. Antes del corte definitivo: sacar un backup vía `/admin/backup?token=...`
   y guardarlo fuera de Railway.
5. Redeployar. Verificar que `/admin/backup` muestre los mismos `counts`
   que el backup previo (o los correctos si había usuarios reales).

## Rollback

Si algo sale mal después de migrar a Postgres:

1. **Revertir el código**: `git revert` del commit de migración, o
   redeployar el commit anterior con `railway up` apuntando a esa revisión.
2. **Volver a SQLite**: borrar la variable `DATABASE_URL` del servicio
   `competitorwatch` (no del servicio Postgres) y redeployar — `db.py` cae
   a SQLite automáticamente. **Se pierden los datos escritos en Postgres
   después de la migración** si no se exportan antes con `/admin/backup`.
3. **Restaurar un backup**: el JSON de `/admin/backup` tiene `users`,
   `competitors` y `snapshots` completos (incluye password hashes, no
   contraseñas en texto plano) — se puede reinsertar a mano o con un script
   corto en la base que corresponda.
4. El servicio de Postgres en Railway no se borra en un rollback de código:
   sigue existiendo con los datos que tenía, así que un rollback de la app
   no pierde nada del lado de la base salvo que se borre el servicio a mano.

## Notas técnicas

- El scraper bloquea URLs que resuelvan a IPs privadas/loopback (SSRF guard).
  Un usuario no puede usar el scraper como proxy hacia la red interna.
- Rate limiting: 10 intentos de login por minuto, 20 chequeos manuales por
  minuto (por IP).
- CSRF: todos los formularios POST requieren `csrf_token`. El webhook de
  Mercado Pago está exento (lo llama un servidor externo, no un navegador).
- `bot.py` / `targets.json` son el script standalone original (pre-SaaS),
  no los usa la app web — quedan como referencia.
