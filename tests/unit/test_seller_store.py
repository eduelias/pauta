"""Seller permissions at the database and Store boundary, before onboarding is enabled."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

import pg
from pauta.db import Invalid, NotFound
from pauta.scope import Denied, Scope, acting


@pytest.fixture()
def sellers(store):
    a = pg.member("Parceiro A")
    b = pg.member("Parceiro B")
    with pg.control() as db:
        db.execute("UPDATE membership SET role='seller' WHERE account IN (?,?)", (a, b))
    house = store.save_client({"name": "House"})
    own = store.save_client({"name": "Assigned"})
    other = store.save_client({"name": "Other"})
    with store.db() as db:
        db.executemany(
            "INSERT INTO assignment(account, client) VALUES (?,?)",
            [(a, own["id"]), (b, other["id"])],
        )
    return Scope(1, a, "seller"), Scope(1, b, "seller"), own, other, house


def test_seller_database_reads_only_assignments_and_no_finance(store, sellers):
    a, _, own, other, house = sellers
    with acting(a):
        with store.db() as db:
            assert [r["id"] for r in db.execute("SELECT * FROM client")] == [own["id"]]
        for forbidden in (other, house):
            with pytest.raises(NotFound):
                store.client(forbidden["id"])
        for table in ("billing", "payment", "meta_connection", "meta_log"):
            with pytest.raises(Denied), store.db() as db:
                db.execute(f"SELECT * FROM {table}")
        with pytest.raises(Denied), store.db() as db:
            db.execute("UPDATE client SET billed=0 WHERE id=?", (own["id"],))


def test_seller_without_assignments_or_account_sees_nothing(store, sellers):
    a, *_ = sellers
    with store.db() as db:
        db.execute("DELETE FROM assignment WHERE account=?", (a.account,))
    for who in (a, Scope(1, role="seller")):
        with acting(who), store.db() as db:
            assert db.execute("SELECT count(*) FROM client").fetchone()[0] == 0


def test_seller_creates_unbilled_client_and_can_read_full_assigned_history(store, sellers):
    a, b, own, *_ = sellers
    historical = store.create_request({"client": own["id"], "what": "Existing request"}, None)
    store.comment(historical["id"], "Existing comment", None)
    with acting(a):
        client = store.save_client({"name": "New client"}, by=a.account)
        assert client["billed"] == 0 and client["billing"] is None and client["payments"] == []
        assert store.client(own["id"])["requests"][0]["id"] == historical["id"]
        assert store.request(historical["id"])["events"][-1]["text"] == "Existing comment"
        with pytest.raises(Invalid):
            store.save_client({"name": "New client"}, by=a.account)
    with acting(b):
        assert store.save_client({"name": "New client"}, by=b.account)["id"] != client["id"]
        with pytest.raises(NotFound):
            store.client(client["id"])


def test_seller_files_and_edits_briefing_until_staff_start_work(store, sellers):
    a, _, own, *_ = sellers
    with acting(a):
        request = store.create_request({"client": own["id"], "what": "New campaign"}, a.account)
        assert request["status"] == "todo"
        edited = store.update_request(request["id"], {"what": "Updated"}, a.account)
        assert edited["what"] == "Updated"
        with pytest.raises(Denied):
            store.update_request(request["id"], {"status": "done"}, a.account)
    store.update_request(request["id"], {"status": "doing"}, None)
    before = store.request(request["id"])
    with acting(a), pytest.raises(Denied):
        store.update_request(request["id"], {"what": "Too late"}, a.account)
    assert store.request(request["id"]) == before


def test_concurrent_client_creation_serializes_the_seller_name_check(store, sellers):
    a, *_ = sellers
    gate = Barrier(2)

    def create():
        with acting(a):
            gate.wait(timeout=5)
            try:
                return store.save_client({"name": "Concurrent"}, by=a.account)["id"]
            except Invalid:
                return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: create(), range(2)))
    assert sum(r is not None for r in results) == 1
    with acting(a):
        assert len([c for c in store.clients() if c["name"] == "Concurrent"]) == 1


def test_seller_people_view_hides_other_sellers_and_staff_passkeys(store, sellers):
    a, b, *_ = sellers
    staff = pg.member("Staff")
    with pg.control() as db:
        db.executemany(
            "INSERT INTO passkey(id,account,public_key) VALUES (?,?,?)",
            [("a", a.account, b"a"), ("b", b.account, b"b"), ("staff", staff, b"s")],
        )
    with acting(a), store.db() as db:
        assert {r[0] for r in db.execute("SELECT id FROM account")} == {a.account, staff}
        assert [r[0] for r in db.execute("SELECT account FROM passkey")] == [a.account]
    with acting(a), pytest.raises(Denied), store.db() as db:
        db.execute("SELECT email FROM control.account")


def test_disabled_or_expired_membership_loses_assignment_visibility(store, sellers):
    a, *_ = sellers
    with pg.control() as db:
        db.execute("UPDATE membership SET disabled=1 WHERE account=?", (a.account,))
    with acting(a):
        assert store.clients() == []
        with pytest.raises(Denied):
            store.save_client({"name": "Disabled cannot create"}, by=a.account)
    with pg.control() as db:
        db.execute(
            "UPDATE membership SET disabled=0,expires='2000-01-01' WHERE account=?", (a.account,)
        )
    with acting(a):
        assert store.clients() == []


def test_other_request_ids_cannot_be_read_changed_or_commented_on(store, sellers):
    a, _, _, other, house = sellers
    hidden = [
        store.create_request({"client": c["id"], "what": "Private"}, None) for c in (other, house)
    ]
    with acting(a):
        for r in hidden:
            with pytest.raises(NotFound):
                store.request(r["id"])
            with pytest.raises(NotFound):
                store.update_request(r["id"], {"what": "Changed"}, a.account)
            with pytest.raises(NotFound):
                store.comment(r["id"], "Injected", a.account)
        with pytest.raises(Denied), store.db() as db:
            db.execute(
                "INSERT INTO assignment(account,client) VALUES (?,?)", (a.account, other["id"])
            )


def test_seller_cannot_forge_author_or_write_execution_fields(store, sellers):
    a, b, own, *_ = sellers
    with acting(a):
        for body in ({"status": "doing"}, {"assignee": b.account}, {"done_on": "2026-01-01"}):
            with pytest.raises((Denied, Invalid)):
                store.create_request({"client": own["id"], "what": "x", **body}, a.account)
        with pytest.raises(Denied):
            store.create_request({"client": own["id"], "what": "x"}, b.account)
        assert store.requests() == []


def test_seller_table_inventory_is_explicit_and_ungranted_tables_fail_closed(store, sellers):
    a, *_ = sellers
    readable = {
        "client", "request", "event", "file", "campaign", "meta_account", "insight", "review",
        "report_link", "post", "ig_account", "ig_connection", "option", "setting", "meta",
    }  # fmt: skip
    denied = {
        "billing", "payment", "meta_connection", "meta_log", "assignment", "push_sub", "usage",
    }  # fmt: skip
    with store.db() as db:
        tables = {r[0] for r in db.execute("SELECT tablename FROM pg_tables WHERE schemaname='t1'")}
    assert tables == readable | denied
    with acting(a):
        for table in sorted(readable):
            with store.db() as db:
                db.execute(f"SELECT * FROM {table}").fetchall()
        for table in sorted(denied):
            with pytest.raises(Denied), store.db() as db:
                db.execute(f"SELECT * FROM {table}")
        for table in sorted(tables - {"client", "request"}):
            with pytest.raises(Denied), store.db() as db:
                db.execute(f"DELETE FROM {table}")


def test_seller_reads_only_own_campaigns_posts_files_and_safe_settings(store, sellers):
    a, _, own, other, house = sellers
    requests = []
    with store.db() as db:
        for c in (own, other, house):
            cid = c["id"]
            rid = db.execute(
                "INSERT INTO request(client,what) VALUES (?,?) RETURNING id", (cid, "History")
            ).fetchone()[0]
            requests.append(rid)
            db.execute("INSERT INTO file(request,item,name) VALUES (?,?,'file')", (rid, str(cid)))
            kid = db.execute(
                "INSERT INTO campaign(client,meta_id) VALUES (?,?) RETURNING id", (cid, str(cid))
            ).fetchone()[0]
            db.execute(
                "INSERT INTO insight(meta_id,day,fetched) VALUES (?,'2026-01-01','now')",
                (str(cid),),
            )
            db.execute("INSERT INTO review(campaign,\"on\") VALUES (?,'2026-01-01')", (kid,))
            db.execute("INSERT INTO post(client,media) VALUES (?,?)", (cid, str(cid)))
            db.execute("INSERT INTO ig_account(ig_id,client) VALUES (?,?)", (str(cid), cid))
        db.execute("INSERT INTO setting VALUES ('finance','{}'),('campaigns','{}')")
        db.execute("INSERT INTO meta VALUES ('sync_error','private'),('reload','1')")
    with acting(a), store.db() as db:
        for table in ("campaign", "post", "ig_account"):
            assert [r[0] for r in db.execute(f"SELECT client FROM {table}")] == [own["id"]]
        assert [r[0] for r in db.execute("SELECT request FROM file")] == [requests[0]]
        assert [r[0] for r in db.execute("SELECT meta_id FROM insight")] == [str(own["id"])]
        assert db.execute("SELECT count(*) FROM review").fetchone()[0] == 1
        assert [r[0] for r in db.execute("SELECT key FROM setting")] == ["campaigns"]
        assert [r[0] for r in db.execute("SELECT key FROM meta")] == ["reload"]


def test_seller_helper_is_not_public_and_cannot_be_redirected(store, sellers):
    with store.db() as db:
        helper = db.execute(
            "SELECT prosecdef,proconfig FROM pg_proc WHERE oid='t1.my_clients()'::regprocedure"
        ).fetchone()
        assert helper[0] and helper[1] == ["search_path=pg_catalog"]
        assert not db.execute(
            "SELECT EXISTS (SELECT 1 FROM pg_proc p, aclexplode(p.proacl) a "
            "WHERE p.oid='t1.my_clients()'::regprocedure AND a.grantee=0)"
        ).fetchone()[0]
