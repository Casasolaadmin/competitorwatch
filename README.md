# CompetitorWatch

SaaS que vigila las pricing pages de tus competidores y guarda un historial
de cambios. Multi-usuario, con suscripción paga vía Mercado Pago.

Producción: https://competitorwatch-production.up.railway.app

## Arquitectura

- **Flask** (`app.py`) — rutas web, sesiones, formularios.
- **`db.py`** — capa de base de datos: usa **Postgres** si hay `DATABASE_URL`
  seteada, si no cae a **SQLite** local (solo para desarrollo).
- **`scraper.py`** — descarga una URL y extrae un valor por selector CSS.
  Incluye guard anti-SSRF (bloquea localhost/IPs privadas).
- **`scheduler.py`** — chequea todos los competidores cada 6hs en background
  (APScheduler) y dispara alertas por email en cambios de precio (planes pagos).
- **`billing.py`** — suscripciones recurrentes con Mercado Pago (Preapproval API).
- **`alerts.py`** — envío de emails vía Resend.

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
| `ADMIN_TOKEN` | Sí (prod) | Protege `/admin/backup`. Vacío = endpoint desactivado. |
| `RESEND_API_KEY` | No | Envío de alertas por email (plan Pro/Business). |
| `ALERT_FROM_EMAIL` | No | Remitente de las alertas. Default: `onboarding@resend.dev`. |
| `SQLITE_PATH` | No | Solo dev. Default: `app.db`. |

## Pruebas

```bash
pip install -r requirements.txt
python -m pytest test_app.py -v
```

Corren contra un SQLite temporal, no tocan Postgres ni producción. Cubren:
signup/login, aislamiento de datos entre usuarios, límite del plan trial,
protección del endpoint de backup, y el guard anti-SSRF del scraper.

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
