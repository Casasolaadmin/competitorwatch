"""
Capa de base de datos: usa Postgres si hay DATABASE_URL configurada
(producción), si no cae a SQLite (desarrollo local sin instalar nada).
Expone la misma interfaz (`?` como placeholder, filas tipo dict) para
que el resto de la app no sepa ni le importe cuál de las dos hay atrás.
"""

import sqlite3

from flask import g

import config

IS_POSTGRES = bool(config.DATABASE_URL)

if IS_POSTGRES:
    import psycopg2
    import psycopg2.extras


class _Cursor:
    def __init__(self, raw_cursor):
        self._c = raw_cursor

    def fetchone(self):
        r = self._c.fetchone()
        return dict(r) if r is not None else None

    def fetchall(self):
        return [dict(r) for r in self._c.fetchall()]


class _Connection:
    def __init__(self, raw_conn):
        self._conn = raw_conn

    def execute(self, sql, params=()):
        cur = self._conn.cursor()
        if IS_POSTGRES:
            sql = sql.replace("?", "%s")
        cur.execute(sql, params)
        return _Cursor(cur)

    def commit(self):
        self._conn.commit()

    def close(self):
        self._conn.close()


def _raw_connect():
    if IS_POSTGRES:
        return psycopg2.connect(
            config.DATABASE_URL, cursor_factory=psycopg2.extras.RealDictCursor
        )
    conn = sqlite3.connect(config.SQLITE_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def get_connection() -> _Connection:
    """Conexión nueva, standalone (para el scheduler, fuera del contexto Flask)."""
    return _Connection(_raw_connect())


def get_db() -> _Connection:
    """Conexión cacheada en el contexto de request de Flask."""
    if "db" not in g:
        g.db = get_connection()
    return g.db


def close_db(exc=None):
    conn = g.pop("db", None)
    if conn is not None:
        conn.close()


SCHEMA_SQLITE = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    email TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    plan TEXT NOT NULL DEFAULT 'trial',
    mp_preapproval_id TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS competitors (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    url TEXT NOT NULL,
    selector TEXT NOT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY (user_id) REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    competitor_id INTEGER NOT NULL,
    value TEXT,
    checked_at TEXT NOT NULL,
    FOREIGN KEY (competitor_id) REFERENCES competitors(id)
);
"""

SCHEMA_POSTGRES = """
CREATE TABLE IF NOT EXISTS users (
    id SERIAL PRIMARY KEY,
    email TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    plan TEXT NOT NULL DEFAULT 'trial',
    mp_preapproval_id TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS competitors (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    name TEXT NOT NULL,
    url TEXT NOT NULL,
    selector TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS snapshots (
    id SERIAL PRIMARY KEY,
    competitor_id INTEGER NOT NULL REFERENCES competitors(id),
    value TEXT,
    checked_at TEXT NOT NULL
);
"""


def init_db():
    conn = _raw_connect()
    try:
        if IS_POSTGRES:
            conn.cursor().execute(SCHEMA_POSTGRES)
        else:
            conn.executescript(SCHEMA_SQLITE)
        conn.commit()
    finally:
        conn.close()
