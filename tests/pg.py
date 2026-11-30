"""Postgres for the tests: one database per test worker, built by schema.py with `control` and
tenant 1, emptied between tests (docs/designs/2026-11-22_tenants-and-sellers.md, stage 1).

`make db` starts the container (deploy/postgres/compose.yml). Without it the tests that ask
for `database` are skipped, unless PAUTA_PG_REQUIRED is set, as CI does: there no answer is a
failure. The login roles `pauta_system` and `pauta_app` are the cluster's, shared by every
worker; each worker's database is its own.
"""

import os

import psycopg
import pytest

from pauta import schema
from pauta.scope import Database

HOST = os.environ.get("PAUTA_PG_HOST", "127.0.0.1")
PORT = os.environ.get("PAUTA_PG_PORT", "55432")
PASSWORD = os.environ.get("PAUTA_PG_PASSWORD", "pauta-dev")  # the local container's, not a secret
DBNAME = f"pauta_test_{os.environ.get('PYTEST_XDIST_WORKER', 'main')}"


def url(user: str, dbname: str) -> str:
    return f"postgresql://{user}:{PASSWORD}@{HOST}:{PORT}/{dbname}"


def admin():
    return psycopg.connect(url("postgres", "postgres"), autocommit=True, connect_timeout=3)


@pytest.fixture(scope="session")
def pg_database():
    try:
        boss = admin()
    except psycopg.OperationalError as e:
        if os.environ.get("PAUTA_PG_REQUIRED"):
            raise
        pytest.skip(f"no Postgres on {HOST}:{PORT} (make db): {e}")
    with boss:
        # the roles are the cluster's: one worker at a time makes them
        boss.execute("SELECT pg_advisory_lock(7101)")
        for role, rights in (("pauta_system", "CREATEROLE"), ("pauta_app", "NOINHERIT")):
            if not boss.execute("SELECT 1 FROM pg_roles WHERE rolname=%s", (role,)).fetchone():
                boss.execute(f"CREATE ROLE {role} LOGIN {rights} PASSWORD '{PASSWORD}'")
        boss.execute(f"DROP DATABASE IF EXISTS {DBNAME} WITH (FORCE)")
        boss.execute(f"CREATE DATABASE {DBNAME} OWNER pauta_system")
        with psycopg.connect(url("pauta_system", DBNAME)) as system:
            schema.migrate(system, app="pauta_app")
            schema.add_tenant(system, 1, app="pauta_app")
        boss.execute("SELECT pg_advisory_unlock(7101)")
    database = Database(url("pauta_app", DBNAME), url("pauta_system", DBNAME))
    yield database
    database.close()


@pytest.fixture()
def database(pg_database):
    """The worker's database with control and tenant 1, every table empty."""
    with psycopg.connect(url("pauta_system", DBNAME), autocommit=True) as c:
        tables = c.execute(
            "SELECT format('%I.%I', schemaname, tablename) FROM pg_tables "
            "WHERE schemaname IN ('control', 't1') AND tablename NOT IN ('meta', 'tenant', "
            "'tenant_host')"
        ).fetchall()
        c.execute(f"TRUNCATE {', '.join(t for (t,) in tables)} RESTART IDENTITY CASCADE")
    return pg_database
