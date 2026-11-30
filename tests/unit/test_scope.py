"""scope.py: who a transaction runs as, and the adapter that carries Store's SQLite-spelled SQL
to Postgres (docs/designs/2026-11-22_tenants-and-sellers.md, Part A and "A request, end to
end")."""

import ast
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import psycopg
import pytest

import pg
from pauta.scope import NoScope, Scope, acting


def test_a_transaction_with_nobody_named_is_refused_before_it_asks(database):
    with pytest.raises(NoScope), database.transaction():
        pass


def test_staff_run_sqlite_spelled_sql_and_rows_read_by_name_and_position(database):
    with acting(Scope(tenant=1, account=None, role="staff")), database.transaction() as db:
        db.execute("INSERT INTO client(name, notes) VALUES (?, ?)", ("Ação", "50% off"))
        row = db.execute("SELECT id, name FROM client WHERE notes = ?", ("50% off",)).fetchone()
    assert (row["name"], row[1], dict(row)) == ("Ação", "Ação", {"id": 1, "name": "Ação"})


# a role is the environment's: its name starts with the database's (two environments in one
# Postgres never share one)
STAFF_ROLE = f"{pg.DBNAME}_t1_staff"
WHO = "SELECT current_user, current_setting('search_path'), current_setting('pauta.account', true)"


def test_each_transaction_runs_as_its_own_scope_and_leaves_nothing_behind(database):
    """16 threads on a pool of 8, each scope checked inside its own transaction (Part A)."""
    scopes = [
        (Scope(tenant=1, account=7, role="staff"), (STAFF_ROLE, "t1, pauta", "7")),
        (Scope(tenant=1, account=None, role="staff"), (STAFF_ROLE, "t1, pauta", "")),
        (Scope(tenant=1, role="system"), ("pauta_system", "t1, pauta", "")),
        (Scope(tenant=None, account=3, role="system"), ("pauta_system", "control, pauta", "3")),
    ]

    def run(i):
        scope, expected = scopes[i % len(scopes)]
        with acting(scope), database.transaction() as db:
            seen = tuple(db.execute(WHO).fetchone())
            if i % 5 == 0:  # a failed transaction must not leave its settings either
                with pytest.raises(psycopg.errors.DivisionByZero):
                    db.execute("SELECT 1/0")
                return seen == expected
        return seen == expected

    with ThreadPoolExecutor(16) as pool:
        assert all(pool.map(run, range(400)))
    for _ in range(8):  # every connection back in the app's pool is its bare login again
        with database._app.connection() as pg:
            assert tuple(pg.execute(WHO).fetchone()) == ("pauta_app", '"$user", public', "")


def test_the_adapter_carries_what_sqlite_spelling_means(database):
    """Part A: `IS ?` is null-safe, a bool is stored 0/1, an integer SUM() is an int."""
    with acting(Scope(tenant=1, role="staff")), database.transaction() as db:
        db.executemany(
            "INSERT INTO client(name, since, billed) VALUES (?, ?, ?)",
            [("A", None, True), ("B", "2026-01-01", False), ("C", "2026-02-01", True)],
        )
        names = "SELECT string_agg(name, '' ORDER BY name) FROM client WHERE since "
        assert db.execute(names + "IS ?", (None,)).fetchone()[0] == "A"
        assert db.execute(names + "IS NOT ?", (None,)).fetchone()[0] == "BC"
        assert db.execute(names + "IS ?", ("2026-01-01",)).fetchone()[0] == "B"
        total = db.execute("SELECT SUM(billed), SUM(billed) / 2.0 FROM client").fetchone()
    assert (total[0], type(total[0]), total[1]) == (2, int, 1.0)


def test_no_sql_in_the_code_has_a_question_mark_inside_a_quoted_string():
    """The adapter turns every ? into a placeholder, so one inside '...' would break silently."""
    src = Path(__file__).parents[2] / "src" / "pauta"
    found = [
        f"{path.name}:{node.lineno}"
        for path in src.rglob("*.py")
        for node in ast.walk(ast.parse(path.read_text()))
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and re.search(r"\b(SELECT|INSERT|UPDATE|DELETE)\b", node.value)
        and any("?" in quoted for quoted in re.findall(r"'(?:[^']|'')*'", node.value))
    ]
    assert found == []
