"""Who a transaction runs as, and the adapter that carries Store's SQL to Postgres
(docs/designs/2026-11-22_tenants-and-sellers.md, "A request, end to end" and Part A).

A scope says who is asking: a tenant, an account and a role (`staff`, `seller`), or
`system` for the work that must see a whole tenant (the sync, the CLI, the fan-out) or
`control` (sign-in). `server.py` sets it per request and background work sets its own; Store
never passes it on. With no scope there is nothing to run as, and `transaction()` refuses
before it asks the database anything (decision 5).
"""

from __future__ import annotations

import contextlib
import contextvars
import os
import re
import threading
from collections.abc import Iterator
from dataclasses import dataclass

import psycopg
from psycopg.adapt import Dumper, Loader
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from psycopg_pool import ConnectionPool

from .schema import tenant_role


class NoScope(RuntimeError):
    """A transaction was asked for with nobody named: a missing scope is a bug, never 'all'."""


@dataclass(frozen=True)
class Scope:
    tenant: int | None
    account: int | None = None
    role: str = "staff"


_current: contextvars.ContextVar[Scope | None] = contextvars.ContextVar("scope", default=None)


@contextlib.contextmanager
def acting(scope: Scope) -> Iterator[Scope]:
    """Run the block as `scope` (this thread or task only)."""
    token = _current.set(scope)
    try:
        yield scope
    finally:
        _current.reset(token)


def current() -> Scope | None:
    return _current.get()


def thread(target, *args, name: str | None = None) -> threading.Thread:
    """A daemon thread that runs as the scope that started it: a new thread starts with no
    scope (contextvars are not inherited), so work handed to one would otherwise refuse."""
    ctx = contextvars.copy_context()
    return threading.Thread(target=ctx.run, args=(target, *args), name=name, daemon=True)


class Denied(PermissionError):
    """The role this scope runs as may not do that: the database refused (a 403)."""


# ---- the adapter (decision 12) -------------------------------------------------------------
# Store's SQL is written in SQLite's spelling. What text can carry is carried here, once per
# statement text; what it cannot is fixed in the statement itself (Part A's table).


class Row:
    """A row that reads by name and by position, and turns into a dict, as sqlite3.Row does."""

    __slots__ = ("_names", "_values")

    def __init__(self, names: list[str], values):
        self._names, self._values = names, tuple(values)

    def __getitem__(self, k):
        return self._values[self._names.index(k) if isinstance(k, str) else k]

    def keys(self) -> list[str]:
        return list(self._names)

    def __iter__(self):
        return iter(self._values)

    def __len__(self) -> int:
        return len(self._values)

    def __repr__(self) -> str:
        return f"Row({dict(zip(self._names, self._values, strict=True))})"


def _rows(cur):
    names = [c.name for c in cur.description or []]
    return lambda values: Row(names, values)


_TRANSLATED: dict[str, str] = {}


def translate(sql: str) -> str:
    """SQLite's placeholders and null-safe `IS ?` in psycopg's spelling; a literal % doubled."""
    out = _TRANSLATED.get(sql)
    if out is None:
        out = sql.replace("%", "%%")
        out = re.sub(r"\bIS NOT \?", "IS DISTINCT FROM ?", out)
        out = re.sub(r"\bIS \?", "IS NOT DISTINCT FROM ?", out)
        out = _TRANSLATED[sql] = out.replace("?", "%s")
    return out


class _BoolAsInt(Dumper):
    """A Python bool goes in as 1 or 0, as sqlite3 stores it: flags stay integers (goal 9)."""

    oid = psycopg.postgres.types["int8"].oid

    def dump(self, obj):
        return b"1" if obj else b"0"


class _NumericAsNumber(Loader):
    """SUM() of integers is numeric in Postgres; sqlite3 gives an int (or a float)."""

    def load(self, data):
        s = bytes(data).decode()
        return float(s) if "." in s else int(s)


def _configure(conn: psycopg.Connection) -> None:
    conn.adapters.register_dumper(bool, _BoolAsInt)
    conn.adapters.register_loader("numeric", _NumericAsNumber)


class Conn:
    """What Store's code calls on a connection: execute and executemany, sqlite3's way."""

    def __init__(self, pg: psycopg.Connection):
        self._pg = pg

    def execute(self, sql: str, params=()) -> psycopg.Cursor:
        try:
            return self._pg.execute(translate(sql), tuple(params))
        except psycopg.errors.InsufficientPrivilege as e:
            raise Denied(str(e)) from e

    def executemany(self, sql: str, seq) -> None:
        try:
            with self._pg.cursor() as cur:
                cur.executemany(translate(sql), [tuple(p) for p in seq])
        except psycopg.errors.InsufficientPrivilege as e:
            raise Denied(str(e)) from e


class Database:
    """Two pools: the service's own login, which may only switch to tenant roles, and the
    environment's system login, for scopes that say `system`."""

    def __init__(self, app_url: str, system_url: str, max_size: int = 8):
        self._app, self._system = (
            ConnectionPool(
                url,
                min_size=1,
                max_size=max_size,
                open=True,
                # never prepared: a prepared `SELECT *` fails once a migration adds a column
                # under a running server (or a rolled-back release runs on a newer layout)
                kwargs={"row_factory": _rows, "prepare_threshold": None},
                configure=_configure,
            )
            for url in (app_url, system_url)
        )
        self.app_login = conninfo_to_dict(app_url).get("user") or ""
        with self._system.connection() as pg:  # role names carry it (schema.tenant_role)
            self.environment = pg.execute("SELECT current_database()").fetchone()[0]

    @classmethod
    def from_env(cls) -> Database:
        """PAUTA_DB names the server and the environment's database; its two logins are named
        after it (decision 16: `pauta_app` and `pauta_system` for `pauta`). Passwords come
        from libpq's own places: the passfile (PGPASSFILE), or PGPASSWORD on a laptop."""
        url = os.environ.get("PAUTA_DB", "postgresql://127.0.0.1:55432/pauta_local")
        name = conninfo_to_dict(url).get("dbname") or ""
        if not re.fullmatch(r"[a-z_][a-z0-9_]*", name):
            raise RuntimeError(f"PAUTA_DB must name a database: {url!r}")
        return cls(
            make_conninfo(url, user=f"{name}_app"), make_conninfo(url, user=f"{name}_system")
        )

    def system(self) -> psycopg.Connection:
        """A plain connection as the system login, outside any scope: migrations only."""
        return psycopg.connect(self._system.conninfo)

    def close(self) -> None:
        self._app.close()
        self._system.close()

    @contextlib.contextmanager
    def transaction(self):
        scope = _current.get()
        if scope is None:
            raise NoScope("no scope: say who this runs as (scope.acting)")
        system = scope.role == "system"
        role = "" if system else tenant_role(self.environment, scope.tenant, scope.role)
        path = "control, pauta" if scope.tenant is None else f"t{int(scope.tenant)}, pauta"
        account = "" if scope.account is None else str(int(scope.account))
        with (self._system if system else self._app).connection() as pg:  # commits, or rolls back
            # all three last for this transaction only, and go as one statement (Part A)
            pg.execute(
                "SELECT set_config('role', %s, true), set_config('search_path', %s, true), "
                "set_config('pauta.account', %s, true)",
                (role or "none", path, account),
            )
            yield Conn(pg)
