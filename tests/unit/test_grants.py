"""What each role may reach (docs/designs/2026-11-22_tenants-and-sellers.md, Part B and
"Tests"). Stage 1 has the staff role only; the seller's rows of Part C come with stage 2."""

import psycopg
import pytest

import pg
from pauta import schema
from pauta.db import gravatar
from pauta.scope import Denied, Scope, acting


@pytest.fixture()
def two_tenants(database):
    """Tenant 2 beside tenant 1, and three people: Ana in 1, Bruno in 2, Carla in both."""
    with psycopg.connect(pg.url("pauta_system", pg.DBNAME), autocommit=True) as c:
        if not c.execute("SELECT 1 FROM control.tenant WHERE id = 2").fetchone():
            schema.add_tenant(c, 2, app="pauta_app")
        c.execute("TRUNCATE t2.client RESTART IDENTITY CASCADE")
        c.execute(
            "INSERT INTO control.account(id, name, handle, email) VALUES "
            "(1, 'Ana', 'h1', ' Ana@Example.com '), (2, 'Bruno', 'h2', ''), (3, 'Carla', 'h3', '')"
        )
        c.execute(
            "INSERT INTO control.membership(account, tenant, role, is_admin) VALUES "
            "(1, 1, 'staff', 1), (2, 2, 'staff', 0), (3, 1, 'staff', 0), (3, 2, 'staff', 1)"
        )
        c.execute(
            "INSERT INTO control.passkey(id, account, public_key, rp_id) VALUES "
            "('k1', 1, '\\x00', 'pauta.cc'), ('k2', 2, '\\x00', 'pauta.cc')"
        )
        c.execute("INSERT INTO t2.client(name) VALUES ('Do outro')")
    return database


def run(database, scope, sql):
    with acting(scope), database.transaction() as db:
        return [tuple(r) for r in db.execute(sql).fetchall()]


STAFF = Scope(tenant=1, account=1, role="staff")


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT name FROM t2.client",
        "SELECT handle FROM control.account",
        "SELECT public_key FROM control.passkey",
        "SELECT * FROM control.membership",
        "SELECT * FROM control.invite",
        "INSERT INTO t2.client(name) VALUES ('x')",
    ],
)
def test_staff_of_one_tenant_reach_nothing_of_another_or_of_control(two_tenants, sql):
    with pytest.raises(Denied):
        run(two_tenants, STAFF, sql)


def test_the_service_login_has_no_rights_of_its_own(two_tenants):
    with psycopg.connect(pg.url("pauta_app", pg.DBNAME), autocommit=True) as app:
        for sql in ("SELECT 1 FROM t1.client", "SELECT 1 FROM control.account"):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                app.execute(sql)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            app.execute("SET ROLE pauta_system")


def test_a_tenants_people_are_its_members_with_only_the_columns_store_reads(two_tenants):
    """Part B: `account` and `passkey` are views of this tenant's members; no e-mail, no key.
    The avatar is the same hash Store computes from the e-mail today (db.gravatar)."""
    people = run(two_tenants, STAFF, "SELECT * FROM account ORDER BY id")
    keys = run(two_tenants, STAFF, "SELECT * FROM passkey ORDER BY account")
    with acting(STAFF), two_tenants.transaction() as db:
        columns = [c.name for c in db.execute("SELECT * FROM account").description]
    assert columns == ["id", "name", "avatar", "role", "is_admin", "disabled", "created"]
    assert [p[:6] for p in people] == [
        (1, "Ana", gravatar("Ana@Example.com"), "staff", 1, 0),
        (3, "Carla", "", "staff", 0, 0),
    ]
    assert keys == [(1, None, "pauta.cc")]
    # the system role, working for tenant 2, sees tenant 2's people through the same names
    as_system = run(two_tenants, Scope(tenant=2, role="system"), "SELECT name FROM account")
    assert sorted(as_system) == [("Bruno",), ("Carla",)]


def test_staff_read_their_people_and_never_write_them(two_tenants):
    sql = (
        "SELECT v, p FROM unnest(ARRAY['t1.account', 't1.passkey']) v, "
        "unnest(ARRAY['SELECT', 'INSERT', 'UPDATE', 'DELETE']) p "
        f"WHERE has_table_privilege('{pg.DBNAME}_t1_staff', v, p)"
    )
    assert run(two_tenants, Scope(tenant=1, role="system"), sql) == [
        ("t1.account", "SELECT"),
        ("t1.passkey", "SELECT"),
    ]


def test_no_membership_can_name_the_system(database):
    """A member's role picks the database role a request runs as; 'system' would pick the
    system login, so no membership may carry it."""
    aid = pg.member("Ana")
    with pytest.raises(psycopg.errors.CheckViolation), pg.control() as db:
        db.execute("UPDATE membership SET role='system' WHERE account=?", (aid,))
