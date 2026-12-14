"""schema.py: migrating is repeatable and never goes back
(docs/designs/2026-11-22_tenants-and-sellers.md, "The layout" and stage 1)."""

import psycopg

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
