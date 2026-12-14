"""Postgres for the tests: one database per test worker, built by schema.py with `control` and
tenant 1, emptied between tests (docs/designs/2026-11-22_tenants-and-sellers.md, stage 1).

`make db` starts the container (deploy/postgres/compose.yml). Without it the tests that ask
for `database` are skipped, unless PAUTA_PG_REQUIRED is set, as CI does: there no answer is a
failure. The login roles `pauta_system` and `pauta_app` are the cluster's, shared by every
worker; each worker's database is its own.
"""

import contextlib
import os

import psycopg
import pytest

from pauta import schema
from pauta.scope import Database, Scope, acting

HOST = os.environ.get("PAUTA_PG_HOST", "127.0.0.1")
PORT = os.environ.get("PAUTA_PG_PORT", "55432")
PASSWORD = os.environ.get("PAUTA_PG_PASSWORD", "pauta-dev")  # the local container's, not a secret
DBNAME = f"pauta_test_{os.environ.get('PYTEST_XDIST_WORKER', 'main')}"
HOSTS = ("127.0.0.1", "localhost")  # tenant 1's: the API tests' servers and the browser's


_DATABASE: list[Database] = []  # the worker's, for the helpers below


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
            for host in HOSTS:
                system.execute("INSERT INTO control.tenant_host VALUES (%s, 1)", (host,))
        boss.execute("SELECT pg_advisory_unlock(7101)")
    database = Database(url("pauta_app", DBNAME), url("pauta_system", DBNAME))
    _DATABASE[:] = [database]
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
        for meta in ("control.meta", "t1.meta"):  # all but the migration number
            c.execute(f"DELETE FROM {meta} WHERE key <> 'migration'")
    return pg_database


@contextlib.contextmanager
def control():
    """One transaction on `control` as the system: accounts, passkeys, invites, memberships,
    as a test sets them up or looks at them (Store's own scope only sees a tenant's views)."""
    with acting(Scope(None, role="system")), _DATABASE[0].transaction() as db:
        yield db


def member(name: str, *, is_admin=0, disabled=0, email="", id=None, tenant=1, **cols) -> int:
    """An account and its membership of `tenant`, as a join makes them, for tests that need
    people without passkeys. `cols` are the account's own (whatsapp, start)."""
    with control() as db:
        cols = {"name": name, "handle": f"h-{name}-{id or ''}", "email": email, **cols}
        if id is not None:
            cols["id"] = id
        aid = db.execute(
            f"INSERT INTO account({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))}) "
            "RETURNING id",
            tuple(cols.values()),
        ).fetchone()[0]
        db.execute(
            "INSERT INTO membership(account, tenant, role, is_admin, disabled) "
            "VALUES (?, ?, 'staff', ?, ?)",
            (aid, tenant, int(is_admin), int(disabled)),
        )
        if id is not None:  # the identity carries on after the highest id given by hand
            db.execute(
                "SELECT setval(pg_get_serial_sequence('control.account', 'id'), "
                "(SELECT MAX(id) FROM account))"
            )
    return aid


def set_member(aid: int | None = None, tenant=1, **flags) -> None:
    """Change membership flags (is_admin, disabled) as an admin would; every member's when
    `aid` is None."""
    with control() as db:
        for k, v in flags.items():
            assert k in ("is_admin", "disabled"), k
            who, args = ("", ()) if aid is None else (" AND account=?", (aid,))
            db.execute(f"UPDATE membership SET {k}=? WHERE tenant=?{who}", (int(v), tenant, *args))


def account(aid: int, tenant=1) -> dict:
    """The account as sign-in reads it: its own columns and its membership's."""
    with control() as db:
        return dict(
            db.execute(
                "SELECT a.*, m.role, m.is_admin, m.disabled FROM account a JOIN membership m "
                "ON m.account=a.id AND m.tenant=? WHERE a.id=?",
                (tenant, aid),
            ).fetchone()
        )


def dump() -> str:
    """Every row of `control` and tenant 1 as text: what a backup of the database would hold."""
    with psycopg.connect(url("pauta_system", DBNAME)) as c:
        tables = c.execute(
            "SELECT format('%I.%I', schemaname, tablename) FROM pg_tables "
            "WHERE schemaname IN ('control', 't1') ORDER BY 1"
        ).fetchall()
        return "\n".join(
            repr(row) for (t,) in tables for row in c.execute(f"SELECT * FROM {t}").fetchall()
        )


@pytest.fixture()
def empty_database(pg_database):
    """A second database of the worker's, with nothing in it: no layout, no tenant. Its tenant
    roles are named after it (decision 16), so they never meet the worker's own."""
    name = f"{DBNAME}_empty"
    with admin() as boss:
        boss.execute(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")
        boss.execute(f"CREATE DATABASE {name} OWNER pauta_system")
    database = Database(url("pauta_app", name), url("pauta_system", name))
    yield database
    database.close()
