"""Seller permissions at the database and Store boundary, before onboarding is enabled."""

from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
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


def test_seller_keeps_inactive_history_but_cannot_change_lifecycle(store, sellers):
    a, b, own, other, _ = sellers
    request = store.create_request({"client": own["id"], "what": "Histórico"}, None)
    store.save_client({"state": "Encerrado"}, own["id"])
    store.save_client({"state": "Encerrado"}, other["id"])
    with acting(a):
        client = store.client(own["id"])
        assert client["requests"][0]["id"] == request["id"]
        assert client["state_history"][0]["state"] == "Encerrado"
        assert client["billing"] is None and client["payments"] == []
        assert store.save_client({"notes": "Ainda visível"}, own["id"])["notes"] == "Ainda visível"
        for state in ("Ativo", "Pausado", "Encerrado"):
            with pytest.raises(Denied):
                store.save_client({"state": state}, own["id"], a.account)
        with pytest.raises(Denied), store.db() as db:
            db.execute("UPDATE client SET state='Ativo' WHERE id=?", (own["id"],))
        with pytest.raises(Denied):
            store.save_client({"name": "Forged inactive", "state": "Encerrado"}, by=a.account)
        with pytest.raises(Invalid, match="inativo"):
            store.create_request({"client": own["id"], "what": "Novo"}, a.account)
        with store.db() as db:
            assert [r[0] for r in db.execute("SELECT client FROM client_state_event")] == [
                own["id"]
            ]
        with pytest.raises(Denied), store.db() as db:
            db.execute(
                "INSERT INTO request(client,what,created_by) VALUES (?,?,?)",
                (own["id"], "Bypass", a.account),
            )
    store.save_client({"state": "Ativo"}, own["id"])
    with acting(a):
        assert store.create_request({"client": own["id"], "what": "Retomada"}, a.account)
    with acting(b), pytest.raises(NotFound):
        store.client(own["id"])


def test_seller_without_assignments_or_account_sees_nothing(store, sellers):
    a, *_ = sellers
    with store.db() as db:
        db.execute("DELETE FROM assignment WHERE account=?", (a.account,))
    for who in (a, Scope(1, role="seller")):
        with acting(who), store.db() as db:
            assert db.execute("SELECT count(*) FROM client").fetchone()[0] == 0


def test_push_targets_are_active_staff_and_assigned_sellers_except_actor(store, sellers):
    a, b, own, other, house = sellers
    staff = pg.member("Staff")
    disabled = pg.member("Disabled", disabled=1)
    expired = pg.member("Expired")
    with pg.control() as db:
        db.execute("UPDATE membership SET expires='2000-01-01' WHERE account=?", (expired,))
    for aid in (a.account, b.account, staff, disabled, expired):
        store.push_subscribe(aid, f"https://web.push.apple.com/{aid}")
    assert list(store.push_targets(None, own["id"])) == [
        f"https://web.push.apple.com/{a.account}",
        f"https://web.push.apple.com/{staff}",
    ]
    assert list(store.push_targets(staff, other["id"])) == [
        f"https://web.push.apple.com/{b.account}"
    ]
    assert list(store.push_targets(a.account, own["id"])) == [f"https://web.push.apple.com/{staff}"]
    assert not store.push_targets(staff, house["id"])


@pytest.mark.parametrize("role", ["seller", "staff"])
def test_push_devices_are_owned_in_the_database(store, sellers, role):
    a, b, own, other, _ = sellers
    aid = a.account if role == "seller" else pg.member("Staff")
    who = Scope(1, aid, role)
    mine, theirs = "https://web.push.apple.com/mine", "https://web.push.apple.com/theirs"
    store.push_subscribe(b.account, theirs)
    store.create_request({"client": own["id"], "what": "Visible news"}, None)
    store.create_request({"client": other["id"], "what": "Private news"}, None)
    with acting(who):
        store.push_subscribe(aid, mine)
        store.push_subscribe(aid, mine)  # idempotent on this device
        assert store.push_news(aid, mine)[0]["what"] == (
            "Visible news" if role == "seller" else "Private news"
        )
        with pytest.raises(NotFound):
            store.push_news(b.account, theirs)
        with pytest.raises(Denied):
            store.push_subscribe(aid, theirs)
        with pytest.raises(Denied):
            store.push_subscribe(b.account, mine + "-forged")
        store.push_forget(endpoint=theirs)
        with store.db() as db:
            assert [r[0] for r in db.execute("SELECT endpoint FROM push_sub")] == [mine]
        for column, value in (("endpoint", "'replacement'"), ("id", "99"), ("created", "'old'")):
            with pytest.raises(Denied), store.db() as db:
                db.execute(f"UPDATE push_sub SET {column}={value}")
        store.push_forget(endpoint=mine)
        with pytest.raises(NotFound):
            store.push_news(aid, mine)
    with acting(b):
        assert store.push_news(b.account, theirs)[0]["what"] == "Private news"


@pytest.mark.parametrize("inactive", ["disabled=1", "expires='2000-01-01'"])
def test_inactive_seller_cannot_manage_or_read_push_devices(store, sellers, inactive):
    a, _, own, *_ = sellers
    endpoint = "https://web.push.apple.com/inactive"
    with acting(a):
        store.push_subscribe(a.account, endpoint)
    store.create_request({"client": own["id"], "what": "Private news"}, None)
    with pg.control() as db:
        db.execute(f"UPDATE membership SET {inactive} WHERE account=?", (a.account,))
    with acting(a):
        with pytest.raises(NotFound):
            store.push_news(a.account, endpoint)
        with pytest.raises(Denied):
            store.push_subscribe(a.account, endpoint + "new")
        with store.db() as db:
            assert db.execute("SELECT * FROM push_sub").fetchall() == []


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
        "push_sub", "client_state_event",
    }  # fmt: skip
    denied = {
        "billing", "payment", "meta_connection", "meta_log", "assignment", "usage",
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
        for table in sorted(tables - {"client", "request", "push_sub"}):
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


def test_concurrent_staff_assignments_do_not_overwrite_unseen_access(store, sellers):
    a, b, _, _, house = sellers
    gate = Barrier(2)

    def assign(account):
        with acting(Scope(1, role="staff")):
            gate.wait(timeout=5)
            try:
                store.set_client_sellers(
                    house["id"],
                    {
                        "accounts": [account],
                        "expected": [],
                        "confirm_history": True,
                    },
                    None,
                )
                return account
            except Invalid:
                return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(assign, [a.account, b.account]))
    winner = [aid for aid in results if aid is not None]
    assert len(winner) == 1
    assert [s["id"] for s in store.client_sellers(house["id"])["assigned"]] == winner


def test_assignment_failure_rolls_back_grants_and_cannot_use_another_tenant_member(store, sellers):
    a, b, own, _, _ = sellers
    foreign = pg.member("Other tenant seller")
    with pg.control() as db:
        db.execute("INSERT INTO tenant(id,name) VALUES (2,'Other') ON CONFLICT DO NOTHING")
        db.execute("UPDATE membership SET tenant=2,role='seller' WHERE account=?", (foreign,))
    body = {"accounts": [b.account, foreign], "expected": [a.account], "confirm_history": True}
    with acting(Scope(1, role="staff")), pytest.raises(Invalid):
        store.set_client_sellers(own["id"], body, None)
    assert [s["id"] for s in store.client_sellers(own["id"])["assigned"]] == [a.account]
    with acting(a), pytest.raises(Denied):
        store.set_client_sellers(own["id"], body, a.account)
    with acting(a), pytest.raises(Denied):
        store.client_sellers(own["id"])


def test_report_creation_waits_for_a_campaign_move(store, sellers):
    a, b, own, other, _ = sellers
    with store.db() as db:
        kid = db.execute(
            "INSERT INTO campaign(client,name) VALUES (?,'Moving') RETURNING id", (own["id"],)
        ).fetchone()[0]
    started = Barrier(2)

    def report():
        with acting(Scope(1, role="staff")):
            started.wait(timeout=5)
            return store.create_report_link(kid, "2026-01-01", "2026-01-02", ["spend"], None)

    with ThreadPoolExecutor(max_workers=1) as pool:
        with store.db() as db:
            # A campaign move in flight: a report must not observe its old client mid-move.
            db.execute("UPDATE campaign SET client=? WHERE id=?", (other["id"], kid))
            future = pool.submit(report)
            started.wait(timeout=5)
            with pytest.raises(FutureTimeout):
                future.result(timeout=0.3)
        link = future.result(timeout=5)
    with acting(a):
        assert store.report_link(link["token"]) is None
    with acting(b):
        assert store.report_link(link["token"])["live"]


def test_two_staff_cannot_claim_the_same_available_meta_account(store, sellers):
    _, _, own, other, _ = sellers
    store.sync_meta_accounts([{"id": "123", "name": "Available"}])
    gate = Barrier(2)

    def claim(cid):
        with acting(Scope(1, role="staff")):
            gate.wait(timeout=5)
            try:
                store.link_meta_account("123", cid, for_client=cid)
                return cid
            except Invalid:
                return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(claim, [own["id"], other["id"]]))
    winner = [cid for cid in results if cid is not None]
    assert len(winner) == 1
    assert store.meta_accounts()[0]["client"]["id"] == winner[0]


def test_unlinking_an_already_free_account_does_not_detach_legacy_history(store, sellers):
    _, _, own, other, _ = sellers
    store.sync_meta_accounts([{"id": "123", "name": "Legacy"}])
    with store.db() as db:
        kid = db.execute(
            "INSERT INTO campaign(client,account_id,name) VALUES (?,'123','Legacy') RETURNING id",
            (other["id"],),
        ).fetchone()[0]
    link = store.create_report_link(kid, "2026-01-01", "2026-01-02", ["spend"], None)
    store.link_meta_account("123", None, for_client=own["id"])
    assert store.campaign(kid)["client"] == other["id"]
    assert store.report_link(link["token"])["live"]


def test_request_link_waits_for_move_and_rechecks_client(store, sellers):
    _, _, own, other, _ = sellers
    request = store.create_request({"client": own["id"], "what": "Old request"}, None)
    with store.db() as db:
        kid = db.execute(
            "INSERT INTO campaign(client,name) VALUES (?,'Moving') RETURNING id", (own["id"],)
        ).fetchone()[0]
    gate = Barrier(2)

    def link():
        with acting(Scope(1, role="staff")):
            gate.wait(timeout=5)
            return store.link_campaign_request(kid, request["id"])

    with ThreadPoolExecutor(max_workers=1) as pool:
        with store.db() as db:
            db.execute("UPDATE campaign SET client=? WHERE id=?", (other["id"], kid))
            future = pool.submit(link)
            gate.wait(timeout=5)
            with pytest.raises(FutureTimeout):
                future.result(timeout=0.3)
        with pytest.raises(Invalid):
            future.result(timeout=5)
    assert store.campaign(kid)["request"] is None


def test_sync_refuses_legacy_cross_client_drift_until_staff_confirms_link(store, sellers):
    _, _, own, other, _ = sellers
    store.sync_meta_accounts([{"id": "123", "name": "Account"}])
    store.link_meta_account("123", own["id"])
    with store.db() as db:
        kid = db.execute(
            "INSERT INTO campaign(client,account_id,meta_id,name) "
            "VALUES (?,'123','123456','Legacy') RETURNING id",
            (other["id"],),
        ).fetchone()[0]
    link = store.create_report_link(kid, "2026-01-01", "2026-01-02", ["spend"], None)
    metas = [{"id": "123456", "effective_status": "ACTIVE"}]
    with pytest.raises(Invalid):
        store.sync_campaigns("123", metas, "2026-12-14")
    assert store.campaign(kid)["client"] == other["id"]
    assert store.report_link(link["token"])["live"]
    store.link_meta_account("123", own["id"])
    assert not store.report_link(link["token"])["live"]
    store.sync_campaigns("123", metas, "2026-12-14")
    assert store.campaign(kid)["client"] == own["id"]
