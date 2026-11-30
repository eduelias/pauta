"""schema.py: the Postgres layout holds today's tables, and migrating is repeatable
(docs/designs/2026-11-22_tenants-and-sellers.md, "The layout" and stage 1).

The source of truth is the SQLite file a fresh Store makes today: until Store moves, a column
added there and not here fails this test.
"""

import contextlib
import sqlite3

import psycopg

import pg
from pauta import schema
from pauta.db import Store

CONTROL_TABLES = {"account", "passkey", "invite"}
TYPES = {"INTEGER": "bigint", "TEXT": "text", "REAL": "double precision", "BLOB": "bytea"}
# what Part B changes on purpose: who is an admin, or disabled, is per tenant now
MOVED = {("account", "is_admin"), ("account", "disabled")}
ADDED = {
    ("passkey", "seq"),  # SQLite's rowid as insertion order
    ("report_link", "seq"),
    ("invite", "tenant"),  # an invite belongs to one tenant and carries the role
    ("invite", "role"),
}


def sqlite_columns(tmp_path) -> dict:
    Store(tmp_path / "pauta.db")
    with contextlib.closing(sqlite3.connect(tmp_path / "pauta.db")) as c:
        tables = [r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        return {
            (t, col): (TYPES[kind], bool(notnull or pk))
            for t in tables
            for _, col, kind, notnull, _, pk in c.execute(f"PRAGMA table_info({t})")
            if (t, col) not in MOVED
        }


def postgres_columns(conn, tenant_schema: str) -> dict:
    rows = conn.execute(
        "SELECT table_schema, table_name, column_name, data_type, is_nullable = 'NO' "
        "FROM information_schema.columns c JOIN information_schema.tables USING "
        "(table_schema, table_name) WHERE table_type = 'BASE TABLE' AND (table_schema = %s "
        "OR (table_schema = 'control' AND table_name = ANY(%s)) "
        "OR (table_schema = 'control' AND table_name = 'meta'))",
        (tenant_schema, list(CONTROL_TABLES)),
    ).fetchall()
    return {
        (t, col): (kind, notnull)
        for s, t, col, kind, notnull in rows
        if (t, col) not in ADDED and not (s == "control" and t == "meta")
    }


def test_control_and_a_tenant_hold_todays_tables_and_columns(database, tmp_path):
    """Every table and column of today's SQLite file, the same type and NOT NULL, split
    between `control` (account, passkey, invite) and the tenant's schema (the rest)."""
    with psycopg.connect(pg.url("pauta_system", pg.DBNAME)) as c:
        assert postgres_columns(c, "t1") == sqlite_columns(tmp_path)


def catalog(conn) -> list:
    return conn.execute(
        "SELECT n.nspname, c.relname, c.relkind, c.relacl::text, "
        "(SELECT string_agg(a.attname || ':' || format_type(a.atttypid, a.atttypmod), ',' "
        " ORDER BY a.attnum) FROM pg_attribute a WHERE a.attrelid = c.oid AND a.attnum > 0) "
        "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname IN ('control', 'pauta', 't1') ORDER BY 1, 2"
    ).fetchall()


def test_migrating_again_changes_nothing(database):
    with psycopg.connect(pg.url("pauta_system", pg.DBNAME)) as c:
        before = catalog(c)
        schema.migrate(c, app="pauta_app")
        assert catalog(c) == before
        assert c.execute("SELECT value FROM t1.meta WHERE key = 'migration'").fetchone() == (
            str(len(schema.TENANT)),
        )
