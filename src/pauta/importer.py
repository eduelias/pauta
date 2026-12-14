"""`pauta import-sqlite`: release 1.19's SQLite file into an empty Postgres database, as tenant 1
(docs/designs/2026-11-22_tenants-and-sellers.md, "The cut-over", goal 10).

One transaction: the layout, tenant 1 and its addresses, every table copied with its ids, the
identity counters set past them, then every table read back and compared with the file, row
count and checksum. Any refusal or difference rolls all of it back. The file is opened read-only
and stays as it is: a rollback to the SQLite release reads it.

The files beside it (`pauta.db.<name>`: keys, secrets, tokens, Publicações' media, the
thumbnail cache) get their places in paths.py's layout as the last step before the commit. They
are hard links, not copies: the old names stay, so a rollback to the SQLite release finds its
files, and nothing takes twice the room. A place already taken refuses the import; a failure
removes the new names again.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import sqlite3
from pathlib import Path

import psycopg

from . import paths, schema
from .scope import Database

SQLITE_LAYOUT = "18"  # meta's `schema` in the last SQLite release (1.19)
TENANT = 1
# The file's tables, in an order that copies a row after the rows it refers to. These three
# are control's; the rest are tenant 1's.
CONTROL = ("account", "passkey", "invite")
TABLES = (
    *CONTROL,
    "client", "request", "event", "file", "option", "setting", "billing", "payment",
    "meta_account", "campaign", "review", "insight", "meta_connection", "meta_log", "usage",
    "report_link", "push_sub", "post", "ig_connection", "ig_account", "meta",
)  # fmt: skip
# per tenant in Postgres, on the account in SQLite
MEMBERSHIP = ("is_admin", "disabled")
# made in this order: SQLite's rowid, Postgres's `seq`
ORDERED = ("passkey", "report_link")


class Refused(Exception):
    """The file or the database is not one to import: nothing was written."""


class Mismatch(Exception):
    """A table read back differs from the file: nothing was kept."""


def import_sqlite(
    path: Path, database: Database, hosts: list[str], state: Path | None = None
) -> dict[str, int]:
    """Copy the file at `path` into `database` as tenant 1 on `hosts`, and the files beside it
    into the state directory `state` (the file's own folder by default). The rows per table."""
    path = Path(path)
    if not path.is_file():
        raise Refused(f"no SQLite file at {path}")
    sq = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    linked = []
    try:
        tables = _columns(sq)
        with database.system() as conn, conn.transaction():
            schema.migrate(conn, app=database.app_login)
            if row := conn.execute("SELECT min(id) FROM control.tenant").fetchone()[0]:
                raise Refused(f"database {database.environment} already has tenant {row}")
            moves = _side_files(path, paths.Paths(state or path.parent, TENANT))
            schema.add_tenant(conn, TENANT, app=database.app_login)
            _known(conn, tables)
            _same_name(sq, conn)
            for host in hosts:
                conn.execute(
                    "INSERT INTO control.tenant_host(host, tenant) VALUES (%s, %s)",
                    (host.lower(), TENANT),
                )
            _copy(sq, conn, tables)
            counts = compare(sq, conn)
            _link(moves)
            linked = [new for _, new in moves]
            return counts
    except psycopg.IntegrityError:
        # A deferred constraint can refuse COMMIT after _link succeeded. The database
        # rolled back; remove only our new names. An unknown network outcome needs inspection.
        for new in linked:
            if new.is_dir():
                shutil.rmtree(new)
            else:
                new.unlink(missing_ok=True)
        raise
    finally:
        sq.close()


def _side_files(path: Path, to: paths.Paths) -> list[tuple[Path, Path]]:
    """The files release 1.19 keeps beside `path`, each with its place in the layout. A write
    a stop cut short (`.tmp`) stays behind; a place already taken refuses the import."""
    prefix = f"{path.name}."
    moves = []
    for old in sorted(path.parent.iterdir()):
        name = old.name.removeprefix(prefix)
        if name == old.name or name.endswith(".tmp"):
            continue
        if name not in paths.ENVIRONMENT and name.split(".")[0] not in paths.TENANT:
            continue
        new = to.of(name)
        if new.exists():
            raise Refused(f"{new.relative_to(to.state)} is there already: move it away first")
        moves.append((old, new))
    return moves


def _link(moves: list[tuple[Path, Path]]) -> None:
    """Each file under its new name too (a folder: each file in it). All of them, or none."""
    made = []
    try:
        for old, new in moves:
            made.append(new)
            if old.is_dir():
                shutil.copytree(old, new, copy_function=os.link)
            else:
                os.link(old, new)
    except BaseException:
        for new in made:
            if new.is_dir():
                shutil.rmtree(new)
            else:
                new.unlink(missing_ok=True)
        raise


def _columns(sq: sqlite3.Connection) -> dict[str, list[str]]:
    """Each table's columns, once the file is known to be release 1.19's layout."""
    try:
        layout = sq.execute("SELECT value FROM meta WHERE key='schema'").fetchone()
    except sqlite3.DatabaseError as e:  # not a database, or not Pauta's
        raise Refused(f"not Pauta's SQLite file: {e}") from e
    layout = layout and layout[0]
    if layout != SQLITE_LAYOUT:
        raise Refused(f"the file has layout {layout}, not {SQLITE_LAYOUT} (release 1.19)")
    found = {
        name
        for (name,) in sq.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        )
    }
    if extra := sorted(found - set(TABLES)):
        raise Refused(f"the file has a table this release doesn't know: table {extra[0]}")
    if missing := [t for t in TABLES if t not in found]:
        raise Refused(f"the file has no table {missing[0]}")
    return {t: [r[1] for r in sq.execute(f"PRAGMA table_info({t})")] for t in TABLES}


def _known(conn: psycopg.Connection, tables: dict[str, list[str]]) -> None:
    """Every column of the file has a place in Postgres: a later release's file is refused."""
    for table, columns in tables.items():
        here = {
            c
            for (c,) in conn.execute(
                "SELECT attname FROM pg_attribute WHERE attrelid = %s::regclass AND attnum > 0 "
                "AND NOT attisdropped",
                (_target(table),),
            )
        }
        if table == "account":
            here |= set(MEMBERSHIP)
        if extra := [c for c in columns if c not in here]:
            raise Refused(
                f"the file has a column this release doesn't know: column {table}.{extra[0]}"
            )


def _same_name(sq: sqlite3.Connection, conn: psycopg.Connection) -> None:
    """Two clients that SQLite's NOCASE told apart and Postgres's `nocase` doesn't ("AÇÃO" and
    "ação", decision 14) would break the unique name: a person picks one name first."""
    names = [n for (n,) in sq.execute("SELECT name FROM client")]
    pairs = conn.execute(
        "WITH n AS (SELECT unnest(%s::text[]) AS name) "
        'SELECT x.name, y.name FROM n x JOIN n y ON x.name < y.name COLLATE "C" '
        "AND x.name = y.name COLLATE pauta.nocase ORDER BY 1, 2",
        (names,),
    ).fetchall()
    if pairs:
        listed = "; ".join(f"{a!r} and {b!r}" for a, b in pairs)
        raise Refused(f"clients whose names are one name in Postgres, rename one first: {listed}")


def _target(table: str) -> str:
    return f"control.{table}" if table in CONTROL else f"t{TENANT}.{table}"


def _quoted(columns) -> str:
    return ", ".join(f'"{c}"' for c in columns)


def _copy(sq: sqlite3.Connection, conn: psycopg.Connection, tables: dict[str, list[str]]):
    for table, columns in tables.items():
        if table == "account":
            kept = [c for c in columns if c not in MEMBERSHIP]
            _copy_rows(sq, conn, table, kept)
            rows = sq.execute(f"SELECT id, {_quoted(MEMBERSHIP)} FROM account ORDER BY rowid")
            with conn.cursor().copy(
                "COPY control.membership (account, tenant, role, is_admin, disabled) FROM STDIN"
            ) as copy:
                for aid, is_admin, disabled in rows:
                    copy.write_row((aid, TENANT, "staff", is_admin, disabled))
        elif table == "invite":
            _copy_rows(sq, conn, table, columns, tenant=TENANT, role="staff")
        else:
            _copy_rows(sq, conn, table, columns)
    # the next id of every table comes after the copied ones
    for table, column in conn.execute(
        "SELECT format('%%I.%%I', table_schema, table_name), column_name "
        "FROM information_schema.columns WHERE is_identity = 'YES' "
        "AND identity_generation = 'BY DEFAULT' AND table_schema IN ('control', %s)",
        (f"t{TENANT}",),
    ).fetchall():
        conn.execute(
            f"SELECT setval(pg_get_serial_sequence(%s, %s), "
            f"coalesce((SELECT max({column}) FROM {table}), 0) + 1, false)",
            (table, column),
        )


def _copy_rows(sq, conn, table: str, columns: list[str], **fixed) -> None:
    names = [*columns, *fixed]
    with conn.cursor().copy(f"COPY {_target(table)} ({_quoted(names)}) FROM STDIN") as copy:
        for row in sq.execute(f"SELECT {_quoted(columns)} FROM {table} ORDER BY rowid"):
            copy.write_row((*row, *fixed.values()))


def compare(sq: sqlite3.Connection, conn: psycopg.Connection) -> dict[str, int]:
    """Read every table back and compare it with the file: the same rows, in the same order
    where the order is kept. The rows per table, or Mismatch naming the first that differs."""
    counts = {}
    for table, columns in _columns(sq).items():
        mine = sq.execute(f"SELECT {_quoted(columns)} FROM {table} ORDER BY rowid").fetchall()
        theirs = conn.execute(_read_back(table, columns)).fetchall()
        a, b = _digest(table, mine), _digest(table, theirs)
        if a != b:
            raise Mismatch(
                f"table {table}: {len(mine)} rows in the file, {len(theirs)} in Postgres, "
                f"checksum {a[:12]} against {b[:12]}"
            )
        counts[table] = len(mine)
    return counts


def _read_back(table: str, columns: list[str]) -> str:
    """The SQL that reads Postgres's copy of `table` with the file's columns, in its order."""
    if table == "account":
        cols = ", ".join(f'm."{c}"' if c in MEMBERSHIP else f'a."{c}"' for c in columns)
        return (
            f"SELECT {cols} FROM control.account a JOIN control.membership m "
            f"ON m.account = a.id AND m.tenant = {TENANT}"
        )
    where = " WHERE key <> 'migration'" if table == "meta" else ""  # the layout's own number
    order = " ORDER BY seq" if table in ORDERED else ""
    return f"SELECT {_quoted(columns)} FROM {_target(table)}{where}{order}"


def _digest(table: str, rows) -> str:
    """A checksum of the rows as values, whichever side read them. The order counts only
    where it was kept; elsewhere SQLite's rowid order means nothing to Postgres."""
    lines = [repr(tuple(_value(v) for v in row)) for row in rows]
    if table not in ORDERED:
        lines.sort()
    return hashlib.sha256("\n".join(lines).encode()).hexdigest()


def _value(v):
    """1500.0 and 1500 are one number on both sides (a REAL column holding a whole one)."""
    return int(v) if isinstance(v, float) and v.is_integer() else v
