"""The Store: clients, requests, their timeline, lists, people and backups."""

import sqlite3
from datetime import UTC, date, datetime, timedelta

import pytest

from ledger import a_day_passes
from pauta import meta
from pauta.db import DEFAULT_OPTIONS, SCHEMA_VERSION, Invalid, NotFound, Store, team_today
from pauta.finance import add_months


@pytest.fixture()
def client(store):
    return store.save_client({"name": "Clínica Bem Estar", "segment": "Estética"})


def new_request(store, client, **extra):
    return store.create_request({"client": client["id"], "what": "Campanha", **extra}, None)


# ---- schema and options ------------------------------------------------------------------


def test_fresh_database(store):
    with store.db() as conn:
        version = conn.execute("SELECT value FROM meta WHERE key='schema'").fetchone()[0]
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert version == str(SCHEMA_VERSION)
    opts = store.options()
    for lst, values in DEFAULT_OPTIONS.items():
        assert opts[lst] == values
    assert opts["status"]["done"] == "Concluído"


def test_the_schema_number_never_goes_down(tmp_path):
    path = tmp_path / "x.db"
    with Store(path).db() as conn:  # a newer release was here, then a rollback to this one
        conn.execute("UPDATE meta SET value=? WHERE key='schema'", (str(SCHEMA_VERSION + 3),))
    with Store(path).db() as conn:
        version = conn.execute("SELECT value FROM meta WHERE key='schema'").fetchone()[0]
    assert version == str(SCHEMA_VERSION + 3)


def test_this_release_runs_on_a_database_a_newer_one_added_to(tmp_path):
    """The rollback promise: later releases only add, so this one must not mind a column it
    does not know on every table, nor a table it does not know."""
    path = tmp_path / "x.db"
    with Store(path).db() as conn:
        tables = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        ).fetchall()
        for (table,) in tables:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN from_later TEXT NOT NULL DEFAULT ''")
        conn.execute("CREATE TABLE from_later (id INTEGER PRIMARY KEY, note TEXT)")
    store = Store(path)  # starts again on it
    c = store.save_client({"name": "Padaria Pão Quente", "since": "2026-01-05"})
    store.set_billing(c["id"], {"amount": "250"}, None)
    store.add_payment(c["id"], {"paid_on": "2026-10-29", "amount": "1.500,00"}, None)
    r = store.create_request({"client": c["id"], "what": "Campanha"}, None)
    store.comment(r["id"], "Feito", None)
    assert store.update_request(r["id"], {"status": "done"}, None)["status"] == "done"
    assert [e["kind"] for e in store.request(r["id"])["events"]] == ["created", "comment", "status"]
    assert store.client(c["id"])["billing"]["amount"] == 250
    assert store.finance()["received_total"] == 1500
    assert store.clients() and store.requests() and store.members() == []
    assert store.set_options("kind", ["Só isso"]) and store.table("billing")
    store.delete_request(r["id"])
    store.delete_client(c["id"])


def test_reopening_keeps_data_and_edited_lists(tmp_path):
    s1 = Store(tmp_path / "x.db")
    s1.save_client({"name": "Kept"})
    s1.set_options("kind", ["Só isso"])
    s2 = Store(tmp_path / "x.db")
    assert [c["name"] for c in s2.clients()] == ["Kept"]
    assert s2.options()["kind"] == ["Só isso"]  # defaults are only seeded once


def test_set_options(store):
    assert store.set_options("goal", [" Vendas ", "vendas", "", "Leads"]) == ["Vendas", "Leads"]
    assert len(store.set_options("segment", [f"s{i}" for i in range(80)])) == 50
    with pytest.raises(Invalid):
        store.set_options("status", ["x"])  # fixed lists aren't editable
    with pytest.raises(Invalid):
        store.set_options("kind", ["", "  "])
    with pytest.raises(Invalid):
        store.set_options("kind", "not a list")


# ---- clients -------------------------------------------------------------------------------


def test_client_create_update_delete(store, client):
    assert client["state"] == "Ativo" and client["access"] == "Pendente"
    with pytest.raises(Invalid, match="nome"):
        store.save_client({"segment": "x"})
    with pytest.raises(Invalid, match="já existe"):
        store.save_client({"name": "clínica bem estar"})  # case-insensitive
    updated = store.save_client({"access": "Liberado"}, client["id"])
    assert updated["access"] == "Liberado" and updated["name"] == client["name"]
    assert store.save_client({"name": "Clínica Bem Estar"}, client["id"])["id"] == client["id"]
    with pytest.raises(NotFound):
        store.save_client({"notes": "x"}, 999)
    store.delete_client(client["id"])
    with pytest.raises(NotFound):
        store.client(client["id"])
    with pytest.raises(NotFound):
        store.delete_client(client["id"])


def test_client_with_requests_cannot_be_deleted(store, client):
    new_request(store, client)
    with pytest.raises(Invalid, match="Encerrado"):
        store.delete_client(client["id"])


def test_client_counts(store, client):
    new_request(store, client)
    new_request(store, client, status="done")
    other = store.save_client({"name": "Antiga", "state": "Encerrado"})
    rows = store.clients()
    assert [r["name"] for r in rows] == ["Clínica Bem Estar", "Antiga"]  # closed ones last
    assert rows[0]["open_requests"] == 1 and rows[0]["total_requests"] == 2
    assert store.client(other["id"])["requests"] == []


# ---- requests ------------------------------------------------------------------------------


def test_create_request_defaults(store, client):
    r = new_request(store, client)
    assert r["status"] == "todo" and r["priority"] == "Média" and r["done_on"] is None
    assert r["client_info"]["name"] == "Clínica Bem Estar"
    assert [e["kind"] for e in r["events"]] == ["created"]
    with pytest.raises(Invalid, match="descreva"):
        store.create_request({"client": client["id"], "what": "  "}, None)


def test_request_created_done_gets_a_done_date(store, client):
    r = new_request(store, client, status="done")
    assert r["done_on"] == team_today().isoformat()
    r = new_request(store, client, status="done", done_on="2026-01-02")
    assert r["done_on"] == "2026-01-02"


def test_update_logs_status_and_edits(store, client):
    r = new_request(store, client)
    same = store.update_request(r["id"], {"what": "Campanha", "priority": "Média"}, None)
    assert len(same["events"]) == 1  # nothing changed, nothing logged
    r = store.update_request(r["id"], {"status": "doing", "budget": "300", "due": ""}, None)
    events = [(e["kind"], e["text"]) for e in r["events"]]
    assert events[1:] == [("status", "todo>doing"), ("edited", "verba")]
    r = store.update_request(r["id"], {"status": "done"}, None)
    assert r["done_on"] == team_today().isoformat()
    assert r["events"][-1]["text"] == "doing>done"  # done_on is not reported as an edit
    with pytest.raises(Invalid):
        store.update_request(r["id"], {"what": ""}, None)
    with pytest.raises(NotFound):
        store.update_request(999, {"status": "doing"}, None)


def test_reopening_keeps_the_first_done_date(store, client):
    r = new_request(store, client, status="done", done_on="2026-01-02")
    store.update_request(r["id"], {"status": "doing"}, None)
    r = store.update_request(r["id"], {"status": "done"}, None)
    assert r["done_on"] == "2026-01-02"


def test_comments(store, client):
    r = new_request(store, client)
    r = store.comment(r["id"], "  Liberado!\r\nObrigado ", None)
    assert r["events"][-1]["text"] == "Liberado!\nObrigado" and r["comments"] == 1
    with pytest.raises(Invalid):
        store.comment(r["id"], "   ", None)
    with pytest.raises(NotFound):
        store.comment(999, "x", None)


def test_delete_request_takes_its_timeline(store, client):
    r = store.comment(new_request(store, client)["id"], "x", None)
    store.delete_request(r["id"])
    with store.db() as conn:
        assert conn.execute("SELECT COUNT(*) FROM event").fetchone()[0] == 0
    with pytest.raises(NotFound):
        store.delete_request(r["id"])
    with pytest.raises(NotFound):
        store.request(r["id"])


def test_requests_newest_first(store, client):
    ids = [new_request(store, client)["id"] for _ in range(3)]
    assert [r["id"] for r in store.requests()] == ids[::-1]


# ---- people and backups --------------------------------------------------------------------


def test_members_never_expose_the_email(store):
    with store.db() as conn:
        conn.execute(
            "INSERT INTO account(name, handle, email) VALUES ('Ana', 'h1', 'ana@example.com')"
        )
        conn.execute("INSERT INTO account(name, handle, disabled) VALUES ('Old', 'h2', 1)")
    ana, old = store.members()
    assert "email" not in ana and len(ana["avatar"]) == 64
    assert old["avatar"] == "" and old["disabled"] == 1 and old["passkeys"] == 0


def test_backup_is_a_working_copy(store, client, tmp_path):
    new_request(store, client)
    out = store.backup(tmp_path / "bk" / "copy.db")
    conn = sqlite3.connect(out)
    try:
        assert conn.execute("SELECT COUNT(*) FROM request").fetchone()[0] == 1
    finally:
        conn.close()


def test_ads_page_is_free_text(store, client):
    c = store.save_client({"ads_page": "  facebook.com/ads/library/?id=123  "}, client["id"])
    assert c["ads_page"] == "facebook.com/ads/library/?id=123"  # not forced into a URL
    c = store.save_client({"ads_page": "pedir ao cliente"}, client["id"])
    assert c["ads_page"] == "pedir ao cliente"
    assert len(store.save_client({"ads_page": "x" * 900}, client["id"])["ads_page"]) == 500


def test_deleting_a_client_with_its_requests(store, client):
    r = store.comment(new_request(store, client)["id"], "x", None)
    new_request(store, client)
    keep = store.save_client({"name": "Outro"})
    kept = new_request(store, keep)
    assert store.delete_client(client["id"], with_requests=True) == 2
    with pytest.raises(NotFound):
        store.request(r["id"])
    assert [x["id"] for x in store.requests()] == [kept["id"]]
    with store.db() as conn:  # timelines went too
        assert (
            conn.execute("SELECT COUNT(*) FROM event WHERE request=?", (r["id"],)).fetchone()[0]
            == 0
        )
    assert store.delete_client(keep["id"], with_requests=True) == 1
    with pytest.raises(NotFound):
        store.delete_client(999, with_requests=True)


def test_schema_v2_gets_the_ads_page_column(tmp_path):
    conn = sqlite3.connect(tmp_path / "old.db")
    conn.executescript(
        "CREATE TABLE client (id INTEGER PRIMARY KEY, name TEXT NOT NULL, segment TEXT NOT NULL "
        "DEFAULT '', contact TEXT NOT NULL DEFAULT '', whatsapp TEXT NOT NULL DEFAULT '', "
        "instagram TEXT NOT NULL DEFAULT '', ad_account TEXT NOT NULL DEFAULT '', access TEXT NOT "
        "NULL DEFAULT 'Pendente', drive_url TEXT NOT NULL DEFAULT '', since TEXT, state TEXT NOT "
        "NULL DEFAULT 'Ativo', notes TEXT NOT NULL DEFAULT '', created TEXT NOT NULL DEFAULT "
        "(datetime('now')), updated TEXT NOT NULL DEFAULT (datetime('now')));"
        "INSERT INTO client(name) VALUES ('Antigo');"
    )
    conn.commit()
    conn.close()
    store = Store(tmp_path / "old.db")
    assert store.clients()[0]["ads_page"] == ""
    assert store.save_client({"ads_page": "x"}, 1)["ads_page"] == "x"


def test_schema_v11_gets_whatsapp_and_passkey_labels(tmp_path):
    """Perfil (decision 10): a WhatsApp per account and a label per passkey, both additive."""
    conn = sqlite3.connect(tmp_path / "old.db")
    conn.executescript(
        "CREATE TABLE account (id INTEGER PRIMARY KEY, name TEXT NOT NULL, handle TEXT NOT NULL "
        "UNIQUE, email TEXT NOT NULL DEFAULT '', is_admin INTEGER NOT NULL DEFAULT 0, disabled "
        "INTEGER NOT NULL DEFAULT 0, session_gen INTEGER NOT NULL DEFAULT 0, created TEXT NOT "
        "NULL DEFAULT (datetime('now')));"
        "CREATE TABLE passkey (id TEXT PRIMARY KEY, account INTEGER NOT NULL REFERENCES "
        "account(id) ON DELETE CASCADE, public_key BLOB NOT NULL, sign_count INTEGER NOT NULL "
        "DEFAULT 0, transports TEXT, created TEXT NOT NULL DEFAULT (datetime('now')), last_used "
        "TEXT, rp_id TEXT NOT NULL DEFAULT '');"
        "INSERT INTO account(name, handle) VALUES ('Antiga', 'h');"
        "INSERT INTO passkey(id, account, public_key) VALUES ('k1', 1, x'00');"
    )
    conn.commit()
    conn.close()
    store = Store(tmp_path / "old.db")
    with store.db() as db:
        version = db.execute("SELECT value FROM meta WHERE key='schema'").fetchone()[0]
        assert version == str(SCHEMA_VERSION)
        acc = dict(db.execute("SELECT * FROM account").fetchone())
        key = dict(db.execute("SELECT * FROM passkey").fetchone())
    assert acc["whatsapp"] == "" and key["label"] == ""
    assert "whatsapp" not in store.members()[0]  # teammates never get the number


# ---- finance: settings, cycles and the ledger (decision 7) ------------------------------


def test_finance_settings_defaults_and_validation(store):
    s = store.finance_settings()
    assert s["enabled"] and s["currency"] == "BRL" and s["amount"] == 100 and s["anchor"]
    s = store.set_finance_settings(
        {"amount": "R$ 150,00", "grace_days": "3", "visibility": "admins"}
    )
    assert s["amount"] == 150 and s["grace_days"] == 3 and s["visibility"] == "admins"
    assert store.finance_settings() == s  # persisted
    with pytest.raises(Invalid):
        store.set_finance_settings({"anchor": "lunar"})
    with pytest.raises(Invalid):
        store.set_finance_settings({"grace_days": 99})
    with pytest.raises(Invalid):
        store.set_finance_settings({"amount": ""})
    assert store.set_finance_settings({"enabled": "false"})["enabled"] is False


def test_a_new_active_client_gets_an_open_cycle(store):
    c = store.save_client({"name": "Nova"})
    assert c["billed"] == 1
    assert c["billing"]["status"] == "awaiting_first" and c["billing"]["amount"] == 100
    paused = store.save_client({"name": "Parada", "state": "Pausado"})
    assert paused["billing"] is None
    store.set_finance_settings({"bill_new_clients": False})
    assert store.save_client({"name": "Cortesia"})["billing"] is None


def test_pausing_closes_the_cycle_and_coming_back_restarts_it(store, client):
    cid = client["id"]
    first = store.add_payment(cid, {"paid_on": "2026-10-29", "amount": 100}, None)
    assert first["billing"]["anchor"] == "2026-10-29" and first["billing"]["months_active"] >= 1
    store.save_client({"state": "Pausado"}, cid)
    assert store.client(cid)["billing"] is None
    a_day_passes(store)
    back = store.save_client({"state": "Ativo"}, cid)
    # a new cycle: the old payment stays in the ledger but no longer anchors anything
    assert back["billing"]["status"] == "awaiting_first" and len(back["payments"]) == 1
    with store.db() as db:
        assert db.execute("SELECT COUNT(*) FROM billing WHERE client=?", (cid,)).fetchone()[0] == 2


def test_a_slip_on_cobrado_keeps_the_cycle_and_its_count(store, client):
    cid = client["id"]
    store.add_payment(cid, {"paid_on": "2026-10-29", "amount": 100}, None)
    assert store.set_billing(cid, {"billed": False}, None)["billing"] is None
    back = store.set_billing(cid, {"billed": True}, None)  # the same day: not a pause
    assert back["billing"]["anchor"] == "2026-10-29" and back["billing"]["months_active"] >= 1
    with store.db() as db:
        assert db.execute("SELECT COUNT(*) FROM billing WHERE client=?", (cid,)).fetchone()[0] == 1


def test_not_billed_means_no_cycle_and_no_panel_row(store, client):
    cid = client["id"]
    off = store.set_billing(cid, {"billed": False}, None)
    assert off["billed"] == 0 and off["billing"] is None
    assert store.finance()["clients"] == []
    on = store.set_billing(cid, {"billed": True, "amount": "250"}, None)
    assert on["billing"]["amount"] == 250
    with pytest.raises(Invalid):
        store.set_billing(cid, {"amount": 0}, None)
    with pytest.raises(NotFound):
        store.set_billing(999, {"amount": 1}, None)


def test_payments_are_voided_never_deleted(store, client):
    cid = client["id"]
    with store.db() as conn:  # 7 records, 8 is someone else
        conn.execute("INSERT INTO account(id, name, handle) VALUES (7, 'Piero', 'h7')")
        conn.execute("INSERT INTO account(id, name, handle) VALUES (8, 'Renato', 'h8')")
    c = store.add_payment(cid, {"paid_on": "2026-10-29", "amount": "100", "method": "Pix"}, 7)
    pid = c["payments"][0]["id"]
    assert c["payments"][0] == {
        **c["payments"][0],
        "amount": 100,
        "method": "Pix",
        "recorded_by": 7,
    }
    with pytest.raises(Invalid):  # not the recorder, not an admin
        store.void_payment(pid, 8, admin=False)
    c = store.void_payment(pid, 8, admin=True)
    assert c["payments"][0]["voided_by"] == 8 and c["payments"][0]["voided_at"]
    assert c["billing"]["status"] == "awaiting_first"  # the anchor went with it
    with pytest.raises(Invalid):
        store.void_payment(pid, 8, admin=True)
    with pytest.raises(NotFound):
        store.void_payment(999, 8, admin=True)
    c = store.add_payment(cid, {"paid_on": "2026-10-30", "amount": 100}, 7)
    assert store.void_payment(c["payments"][0]["id"], 7, admin=False)["billing"]["anchor"] is None


def test_payment_validation(store, client):
    cid = client["id"]
    for bad in (
        {"paid_on": "", "amount": 1},
        {"paid_on": "2026-10-29"},
        {"paid_on": "2026-10-29", "amount": 0},
        {"paid_on": "2026-10-29", "amount": "abc"},
        {"paid_on": "2999-01-01", "amount": 1},
    ):
        with pytest.raises(Invalid):
            store.add_payment(cid, bad, None)
    with pytest.raises(NotFound):
        store.add_payment(999, {"paid_on": "2026-10-29", "amount": 1}, None)


def test_the_panel(store):
    # dates relative to today: the ledger refuses payments in the future
    today = team_today()
    ago = lambda n: (today - timedelta(days=n)).isoformat()  # noqa: E731
    a = store.save_client({"name": "Em dia"})
    b = store.save_client({"name": "Atrasado"})
    c = store.save_client({"name": "Esperando"})
    store.save_client({"name": "Pausado", "state": "Pausado"})
    store.add_payment(a["id"], {"paid_on": ago(10), "amount": 100}, None)
    store.add_payment(b["id"], {"paid_on": ago(70), "amount": 100}, None)
    store.add_payment(b["id"], {"paid_on": ago(40), "amount": 100}, None)
    panel = store.finance()
    assert [r["name"] for r in panel["clients"]] == ["Atrasado", "Esperando", "Em dia"]
    assert panel["counts"] == {"late": 1, "due": 0, "due_soon": 0, "awaiting_first": 1, "paid": 1}
    assert panel["received_total"] == 300 and panel["today"] == today.isoformat()
    assert panel["owed"] == 100 and panel["currency"] == "BRL"
    late = panel["clients"][0]
    assert late["next_due"] == add_months(today - timedelta(days=70), 2).isoformat()
    assert late["months_active"] == 3
    assert late["last_payment"] == {"paid_on": ago(40), "amount": 100}
    assert panel["clients"][2]["last_payment"]["paid_on"] == ago(10)
    assert c["billing"]["status"] == "awaiting_first"
    # what came in each month, newest first, this month always listed
    assert panel["month"] == today.strftime("%Y-%m")
    assert panel["months"][0]["month"] == panel["month"]
    assert sum(m["received"] for m in panel["months"]) == 300
    assert [m["month"] for m in panel["months"]] == sorted(
        {m["month"] for m in panel["months"]}, reverse=True
    )
    # ...and the payments of one month on request
    old = ago(70)[:7]
    older = store.finance(month=old)
    assert older["month"] == old and older["received_month"] >= 100
    assert any(p["name"] == "Atrasado" and p["paid_on"] == ago(70) for p in older["payments"])
    assert "cents" not in older["payments"][0] and older["payments"][0]["amount"] == 100
    empty = store.finance(month="2001-01")
    assert empty["payments"] == [] and empty["received_month"] == 0
    assert any(m["month"] == "2001-01" for m in empty["months"])  # the picker can land on it
    with pytest.raises(Invalid):
        store.finance(month="2026-13")
    with pytest.raises(Invalid):
        store.finance(month="outubro")


def test_panel_rows_carry_the_client_id_not_the_cycle_id(store):
    # 1.5.0 regression: cycle ids drift from client ids as soon as a client is paused and
    # brought back (or one is deleted), and the panel's Registrar posted to the cycle's id
    first = store.save_client({"name": "Delta"})
    store.save_client({"name": "Delta", "state": "Pausado"}, first["id"])  # closes cycle 1
    a_day_passes(store)
    store.save_client({"name": "Delta", "state": "Ativo"}, first["id"])  # opens cycle 2
    isabel = store.save_client({"name": "Isabel"})  # client 2, cycle 3
    rows = {r["name"]: r for r in store.finance()["clients"]}
    assert rows["Delta"]["id"] == first["id"] and rows["Delta"]["billing"] == 2
    assert rows["Isabel"]["id"] == isabel["id"] and rows["Isabel"]["billing"] == 3
    store.add_payment(
        rows["Isabel"]["id"], {"paid_on": team_today().isoformat(), "amount": 100}, None
    )
    assert store.client(isabel["id"])["payments"][0]["amount"] == 100


def test_today_is_the_teams_day_not_the_servers(store, client, monkeypatch):
    # 22:30 on 9 March in São Paulo: UTC and du7 are on the 10th
    monkeypatch.setattr(meta, "_now", lambda: datetime(2031, 3, 10, 1, 30, tzinfo=UTC))
    assert team_today() == date(2031, 3, 9)
    assert new_request(store, client, status="done")["done_on"] == "2031-03-09"
    r = new_request(store, client)
    assert store.update_request(r["id"], {"status": "done"}, None)["done_on"] == "2031-03-09"
    assert store.finance()["today"] == "2031-03-09"
    cid = client["id"]
    with pytest.raises(Invalid):  # the day after tomorrow, as the team counts
        store.add_payment(cid, {"paid_on": "2031-03-11", "amount": 100}, None)
    # the day a cycle opened and the day it closed are the team's too
    with store.db() as conn:
        conn.execute("UPDATE billing SET created='2031-03-10 01:30:00' WHERE client=?", (cid,))
    assert store.client(cid)["billing"]["opened"] == "2031-03-09"
    store.save_client({"state": "Pausado"}, cid)
    with store.db() as conn:
        assert conn.execute("SELECT ended FROM billing").fetchone()[0] == "2031-03-09"


def test_deleting_a_client_takes_its_ledger(store, client):
    store.add_payment(client["id"], {"paid_on": "2026-10-29", "amount": 100}, None)
    store.delete_client(client["id"])
    with store.db() as db:
        assert db.execute("SELECT COUNT(*) FROM payment").fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM billing").fetchone()[0] == 0


def test_schema_v6_opens_a_cycle_for_every_active_client(tmp_path):
    conn = sqlite3.connect(tmp_path / "old.db")
    conn.executescript(
        "CREATE TABLE client (id INTEGER PRIMARY KEY, name TEXT NOT NULL, segment TEXT NOT NULL "
        "DEFAULT '', contact TEXT NOT NULL DEFAULT '', whatsapp TEXT NOT NULL DEFAULT '', "
        "instagram TEXT NOT NULL DEFAULT '', ad_account TEXT NOT NULL DEFAULT '', access TEXT NOT "
        "NULL DEFAULT 'Pendente', drive_url TEXT NOT NULL DEFAULT '', ads_page TEXT NOT NULL "
        "DEFAULT '', since TEXT, state TEXT NOT NULL DEFAULT 'Ativo', notes TEXT NOT NULL DEFAULT "
        "'', created TEXT NOT NULL DEFAULT (datetime('now')), updated TEXT NOT NULL DEFAULT "
        "(datetime('now')));"
        "INSERT INTO client(name) VALUES ('Ativo antigo');"
        "INSERT INTO client(name, state) VALUES ('Encerrado antigo', 'Encerrado');"
    )
    conn.commit()
    conn.close()
    store = Store(tmp_path / "old.db")
    assert store.client(1)["billing"]["status"] == "awaiting_first"
    assert store.client(2)["billing"] is None
    Store(tmp_path / "old.db")  # opening again doesn't double the cycles
    with store.db() as db:
        assert db.execute("SELECT COUNT(*) FROM billing").fetchone()[0] == 1


def test_recent_kinds_are_the_open_ones_and_the_ones_opened_since(store):
    """What an alert must not open again: a (client, kind) with a pedido still open, or
    one created on or after `since`, whatever became of it."""
    a = store.save_client({"name": "Cliente A"})["id"]
    b = store.save_client({"name": "Cliente B"})["id"]
    old = store.create_request({"client": a, "kind": "Novos criativos", "what": "x"}, None)
    store.create_request(
        {"client": a, "kind": "Ajustar verba", "what": "y", "status": "done"}, None
    )
    store.create_request(
        {"client": b, "kind": "Ajustar verba", "what": "z", "status": "cancelled"}, None
    )
    with store.db() as db:
        db.execute("UPDATE request SET created='2026-01-01 10:00:00'")
    assert store.recent_kinds("2026-02-01") == {(a, "Novos criativos")}  # only the open one
    assert store.recent_kinds("2026-01-01") == {
        (a, "Novos criativos"),
        (a, "Ajustar verba"),
        (b, "Ajustar verba"),
    }
    store.update_request(old["id"], {"status": "done"}, None)
    assert store.recent_kinds("2026-02-01") == set()


def test_a_pedido_an_alert_opened_says_so_on_its_timeline(store):
    c = store.save_client({"name": "Cliente A"})["id"]
    r = store.create_request({"client": c, "kind": "Ajustar verba", "what": "x"}, None, alert=True)
    events = [(e["kind"], e["text"], e["account"]) for e in r["events"]]
    assert events == [("created", "alerta", None)]
    assert r["created_by"] is None and r["status"] == "todo" and r["priority"] == "Média"


def test_backup_failure_leaves_no_partial_file_or_tmp(store, tmp_path, monkeypatch):
    dest = tmp_path / "bk" / "copy.db"
    real_connect = sqlite3.connect

    class Broken(sqlite3.Connection):
        def backup(self, *_a, **_kw):
            raise sqlite3.OperationalError("disk full")

    def connect(path, *a, **kw):
        if path == store.path:
            return real_connect(path, *a, factory=Broken, **kw)
        return real_connect(path, *a, **kw)

    monkeypatch.setattr(sqlite3, "connect", connect)
    with pytest.raises(sqlite3.OperationalError, match="disk full"):
        store.backup(dest)
    assert not dest.exists() and list(dest.parent.iterdir()) == []


def test_finance_owed_has_no_float_drift(store):
    a = store.save_client({"name": "Cliente A"})["id"]
    b = store.save_client({"name": "Cliente B"})["id"]
    store.set_billing(a, {"amount": 100.10}, None)
    store.set_billing(b, {"amount": 200.20}, None)
    store.add_payment(a, {"paid_on": "2026-01-01", "amount": 100.10}, None)
    store.add_payment(b, {"paid_on": "2026-01-01", "amount": 200.20}, None)
    fin = store.finance(today=date(2026, 2, 10))
    assert fin["owed"] == 300.3


def test_comment_strips_nul_and_bidi_characters(store, client):
    r = new_request(store, client)
    out = store.comment(r["id"], "oi\x00 \u202emundo", None)
    assert out["events"][-1]["text"] == "oi mundo"
