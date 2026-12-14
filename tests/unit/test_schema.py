"""schema.py: migrating is repeatable and never goes back
(docs/designs/2026-11-22_tenants-and-sellers.md, "The layout" and stage 1)."""

import psycopg
import pytest

import pg
from pauta import schema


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


def test_the_migration_number_never_goes_down(database):
    """A newer release was here, then a rollback to this one: its migrate leaves the newer
    number (and the newer tables) alone."""
    newer = str(len(schema.TENANT) + 3)
    with psycopg.connect(pg.url("pauta_system", pg.DBNAME)) as c:
        c.execute("UPDATE t1.meta SET value = %s WHERE key = 'migration'", (newer,))
        try:
            schema.migrate(c, app="pauta_app")
            number = c.execute("SELECT value FROM t1.meta WHERE key = 'migration'").fetchone()
            assert number == (newer,)
        finally:
            c.execute(
                "UPDATE t1.meta SET value = %s WHERE key = 'migration'", (str(len(schema.TENANT)),)
            )


@pytest.mark.parametrize("layout", ["foundation", "production", "seller"])
def test_seller_migration_preserves_existing_clients_and_history(
    empty_database, monkeypatch, layout
):
    with empty_database.system() as c:
        with monkeypatch.context() as old:
            old.setattr(schema, "CONTROL", schema.CONTROL[:1])
            steps = [schema.TENANT_1]
            if layout == "production":
                steps.append(schema.TENANT_CLIENT_STATE)
            elif layout == "seller":
                steps.append(schema.TENANT_ASSIGNMENTS)
            old.setattr(schema, "TENANT", steps)
            old.setattr(schema, "_grant_seller", lambda *_: None)
            old.setattr(schema, "_grant_staff", lambda *_: None)
            schema.migrate(c, app="pauta_app")
            schema.add_tenant(c, 1, app="pauta_app")
            c.execute("INSERT INTO t1.client(id,name) VALUES (9,'Existing client')")
            c.execute("INSERT INTO t1.request(id,client,what) VALUES (12,9,'Existing request')")
            c.execute("INSERT INTO t1.event(request,kind,text) VALUES (12,'comment','History')")
            if layout == "production":
                c.execute("INSERT INTO t1.client_state_event(client,state) VALUES (9,'Encerrado')")
    with empty_database.system() as c:
        schema.migrate(c, app="pauta_app")
        assert c.execute("SELECT id,name,billed FROM t1.client").fetchall() == [
            (9, "Existing client", 1)
        ]
        assert c.execute("SELECT text FROM t1.event").fetchall() == [("History",)]
        assert c.execute("SELECT count(*) FROM t1.assignment").fetchone() == (0,)
        assert c.execute("SELECT count(*) FROM t1.client_state_event").fetchone() == (
            1 if layout == "production" else 0,
        )
        before = catalog(c)
        schema.migrate(c, app="pauta_app")
        assert catalog(c) == before
