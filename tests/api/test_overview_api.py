"""Visão geral over HTTP (docs/campaign-overview-spec.md): one row per client with the
period's sums, the change against the period before, 14 days of trend, the balance and the
flags; open to members, the reason numbers aren't arriving spelled out to admins only."""

from datetime import date, timedelta

import pytest
from test_campaigns_api import last_30_days, sync_now, synced, today_in_sao_paulo
from test_meta_api import connected

from fakemeta import BALANCE, BUSINESS, expected
from pauta import overview
from pauta import server as server_mod
from pauta.meta import REVOKED, UNAVAILABLE
from softpasskey import call

CLINIC, BAKERY = "Clínica Bem Estar", "Padaria Trigo de Ouro"
KEYS = {"no_data", "stopped", "balance", "volume", "cost", "unseen"}


@pytest.fixture()
def meta(meta_on):
    return meta_on


def get(base, cookie, query=""):
    status, doc, _ = call(f"{base}/api/campaigns/overview{query}", cookie=cookie)
    assert status == 200, doc
    return doc


def by_name(doc):
    return {c["name"]: c for c in doc["clients"]}


def test_a_member_sees_every_client_on_one_row(team, fake_meta):
    base, nato, piero, m = synced(team, fake_meta)
    today = today_in_sao_paulo()
    since, until = last_30_days(today)
    doc = get(base, piero)
    assert (doc["since"], doc["until"]) == (since.isoformat(), until.isoformat())
    assert doc["previous"] == [
        (since - timedelta(days=30)).isoformat(),
        (since - timedelta(days=1)).isoformat(),
    ]
    assert doc["today_included"] is False and doc["last_sync"] == m["last_sync"]
    assert doc["sync_error"] == ""
    rows = by_name(doc)
    assert set(rows) == {CLINIC, BAKERY}
    assert doc["flagged"] == sum(1 for c in doc["clients"] if c["flags"])
    # the ones that need a look come first
    assert [c["level"] for c in doc["clients"]] == sorted(
        (c["level"] for c in doc["clients"]), reverse=True
    )

    clinic = rows[CLINIC]
    limpeza = expected("23850001", since, until, date(2026, 10, 3))
    botox = expected("23850002", since, until, date(2026, 10, 3))
    assert clinic["period"]["spend_cents"] >= limpeza["spend_cents"]
    assert clinic["period"]["link_clicks"] >= limpeza["link_clicks"]
    assert clinic["period"]["spend_cents"] <= limpeza["spend_cents"] + botox["spend_cents"]
    # conversations and leads don't add up: no client-wide Resultados, the click compares
    assert clinic["period"]["mixed"] and clinic["period"]["results"] is None
    assert clinic["change"]["kind"] == "click"
    assert (clinic["campaigns"], clinic["active"], clinic["currency"]) == (2, 2, "BRL")
    # 14 days ending yesterday, oldest first
    assert len(clinic["days"]) == overview.TREND_DAYS
    assert clinic["days"][-1]["day"] == (today - timedelta(days=1)).isoformat()
    assert clinic["days"][-1]["spend_cents"] > 0
    # R$ 5.000,00 of limit, R$ 1.234,56 spent: what is left, at the last 7 days' pace
    left = clinic["balance"]
    assert left["remaining_cents"] == 500000 - 123456
    assert (
        left["days_left"] is not None and left["days_left"] > overview.DEFAULTS["low_balance_days"]
    )
    assert clinic["seen_today"] is None and clinic["last_seen"] is None
    # whom Avisar o cliente writes to: the client's contact and number, as saved
    assert (clinic["contact"], clinic["whatsapp"]) == ("", "")
    cid = clinic["id"]
    saved = {"contact": "Carla Mendes", "whatsapp": "(11) 98888-7777"}
    assert call(f"{base}/api/clients/{cid}", saved, nato, method="PATCH")[0] == 200
    again = by_name(get(base, piero))[CLINIC]
    assert (again["contact"], again["whatsapp"]) == ("Carla Mendes", "(11) 98888-7777")

    bakery = rows[BAKERY]
    assert bakery["balance"] is None  # no limit on the account: Meta gives nothing to divide
    assert bakery["period"]["result_indicator"] == "link_click"
    assert bakery["period"]["results"] == bakery["period"]["link_clicks"] > 0
    for c in doc["clients"]:
        assert {f["key"] for f in c["flags"]} <= KEYS - {"no_data", "unseen", "balance"}
        assert all(f["text"] and f["level"] in (0, 1, 2) for f in c["flags"])


def test_days_of_balance_are_per_ad_account_the_smallest_for_the_client(
    team, fake_meta, monkeypatch, store
):
    """Two ad accounts of one client: R$ 10,00 left on the one that spends about R$ 20 a
    day, R$ 1.000,00 on the other. Summed it reads as weeks of balance; the first account
    stops today, and that is what the row says (with that account's balance)."""
    monkeypatch.setitem(BALANCE, "111", {"spend_cap": "1000", "amount_spent": "0"})
    monkeypatch.setitem(BALANCE, "222", {"spend_cap": "100000", "amount_spent": "0"})
    base, nato, piero = connected(team, fake_meta)
    client = call(f"{base}/api/clients", {"name": "Cliente A"}, nato)[1]
    call(f"{base}/api/meta", cookie=nato)  # reads the accounts into meta_account
    for account in ("111", "222"):
        url = f"{base}/api/meta/accounts/{account}"
        assert call(url, {"client": client["id"]}, nato, method="PATCH")[0] == 200
    sync_now(base, nato)
    (row,) = get(base, piero)["clients"]
    assert row["balance"] == {"remaining_cents": 1000, "days_left": 0}
    assert {"key": "balance", "level": overview.ACT, "text": "saldo acaba hoje"} in row["flags"]
    # its campaigns ended: what is left on an account where nothing runs is not running out
    with store.db() as db:
        db.execute("UPDATE campaign SET state='ended' WHERE account_id='111'")
    (row,) = get(base, piero)["clients"]
    assert row["balance"]["days_left"] != 0
    assert "balance" not in {f["key"] for f in row["flags"]}


def test_a_custom_period_and_its_previous_one(team, fake_meta):
    base, _, piero, _ = synced(team, fake_meta)
    today = today_in_sao_paulo()
    since, until = today - timedelta(days=3), today
    doc = get(base, piero, f"?since={since.isoformat()}&until={until.isoformat()}")
    assert doc["today_included"] is True
    assert doc["previous"] == [
        (since - timedelta(days=4)).isoformat(),
        (since - timedelta(days=1)).isoformat(),
    ]
    status, out, _ = call(
        f"{base}/api/campaigns/overview?since=2026-10-10&until=2026-10-01", cookie=piero
    )
    assert status == 400 and "início" in out["error"]


def test_visto_hoje_shows_and_then_an_old_one_is_flagged(team, fake_meta, store):
    base, nato, piero, _ = synced(team, fake_meta)
    assert call(f"{base}/api/reviews/today", {}, piero)[0] == 200
    rows = by_name(get(base, piero))
    assert rows[CLINIC]["seen_today"]["by"] == "Piero"
    assert rows[CLINIC]["last_seen"] == today_in_sao_paulo().isoformat()
    assert all("unseen" not in {f["key"] for f in c["flags"]} for c in rows.values())
    # three days on, nobody looked again
    old = (today_in_sao_paulo() - timedelta(days=3)).isoformat()
    with store.db() as db:
        db.execute('UPDATE review SET "on"=?', (old,))
    rows = by_name(get(base, piero))
    assert rows[CLINIC]["seen_today"] is None
    assert {"key": "unseen", "level": overview.NOTE, "text": "sem análise há 3 dias"} in rows[
        CLINIC
    ]["flags"]


def test_why_numbers_stopped_is_the_admins_to_read(team, fake_meta, monkeypatch):
    """An ad account the last pass got nothing new for marks its own client, not every
    client of its portfolio; the reason, with the account named, is the admin's to read.
    A revoked portfolio still marks all of its clients."""
    base, nato, piero, _ = synced(team, fake_meta)
    monkeypatch.setattr(server_mod, "MANUAL_SYNC_SECONDS", 0)
    fake_meta.fail_campaigns.add("111")
    sync_now(base, nato)
    for cookie, text in (
        (nato, f"sem dados novos da Meta: conta 111: {UNAVAILABLE}"),
        (piero, "sem dados novos da Meta"),
    ):
        doc = get(base, cookie)
        rows = by_name(doc)
        # only `no_data`: the fake's numbers follow the day of the month, so on the 4th to
        # the 12th the last 7 days cost more per click than the 7 before, and `cost` is due
        marked = [c["name"] for c in doc["clients"] if "no_data" in {f["key"] for f in c["flags"]}]
        assert marked == [CLINIC]
        assert rows[CLINIC]["flags"][0] == {"key": "no_data", "level": overview.ACT, "text": text}
        assert "stopped" not in {f["key"] for f in rows[CLINIC]["flags"]}
    fake_meta.revoke(BUSINESS)
    sync_now(base, nato)
    doc = get(base, nato)
    assert doc["flagged"] == 2
    for c in doc["clients"]:
        assert c["flags"][0]["text"] == f"sem dados novos da Meta: {REVOKED}"


def test_nothing_tracked_is_an_empty_list_and_strangers_get_nothing(team):
    base, nato, _, _ = team
    doc = get(base, nato)
    assert doc["clients"] == [] and doc["flagged"] == 0 and doc["last_sync"] is None
    assert call(f"{base}/api/campaigns/overview")[0] == 401


def test_the_alert_settings_are_the_admins_and_the_rows_follow_them(team, fake_meta, store):
    base, nato, piero, _ = synced(team, fake_meta)
    url = f"{base}/api/campaigns/settings"
    status, cfg, _ = call(url, cookie=nato)
    assert status == 200 and cfg == overview.DEFAULTS
    assert call(url, cookie=piero)[0] == 403
    assert call(url, {"unseen_days": 1}, piero, method="PATCH")[0] == 403
    # everyone's boot carries them: the request page's chooser goes by `tracking_kinds`
    assert call(f"{base}/api/boot", cookie=piero)[1]["campaigns"] == cfg

    old = (today_in_sao_paulo() - timedelta(days=1)).isoformat()
    assert call(f"{base}/api/reviews/today", {}, piero)[0] == 200
    with store.db() as db:
        db.execute('UPDATE review SET "on"=?', (old,))

    def unseen():
        return [
            f["text"]
            for c in get(base, piero)["clients"]
            for f in c["flags"]
            if f["key"] == "unseen"
        ]

    assert unseen() == []  # yesterday is within the default two days
    status, out, _ = call(
        url, {"unseen_days": 1, "tracking_kinds": ["Criar campanha"]}, nato, method="PATCH"
    )
    assert status == 200
    assert out == {**cfg, "unseen_days": 1, "tracking_kinds": ["Criar campanha"]}
    assert unseen() == ["sem análise há 1 dia"] * 2
    assert call(url, {"unseen_days": 0}, nato, method="PATCH")[1]["unseen_days"] == 0
    assert unseen() == []
    status, out, _ = call(url, {"rise_pct": 1}, nato, method="PATCH")
    assert status == 400 and "a alta de custo" in out["error"]
    assert call(f"{base}/api/export", cookie=nato)[1]["campaign_settings"]["unseen_days"] == 0


def test_an_alert_the_team_mapped_opens_one_pedido_after_a_sync(team, fake_meta, monkeypatch):
    """Configurações → Campanhas, "Abrir pedido quando": an alert mapped to a kind opens a
    pedido of that kind for the client at the end of a sync pass, with the alert's sentence
    and the Pauta as author; the next pass doesn't open it again. Nothing is mapped by
    default, so the first sync opened nothing."""
    monkeypatch.setitem(BALANCE, "111", {"spend_cap": "1000", "amount_spent": "0"})  # R$ 10
    monkeypatch.setattr(server_mod, "MANUAL_SYNC_SECONDS", 0)
    base, nato, piero, _ = synced(team, fake_meta)
    assert call(f"{base}/api/requests", cookie=nato)[1] == []
    url = f"{base}/api/campaigns/settings"
    assert call(url, cookie=nato)[1]["open_on"] == {}
    status, out, _ = call(url, {"open_on": {"balance": "Ajustar verba"}}, nato, method="PATCH")
    assert status == 200 and out["open_on"] == {"balance": "Ajustar verba"}
    flags = {c["name"]: c["flags"] for c in get(base, piero)["clients"]}
    balance = [f["text"] for f in flags[CLINIC] if f["key"] == "balance"]
    assert balance == ["saldo acaba hoje"]

    sync_now(base, nato)
    reqs = call(f"{base}/api/requests", cookie=nato)[1]
    assert [(r["client_name"], r["kind"], r["what"], r["status"]) for r in reqs] == [
        (CLINIC, "Ajustar verba", balance[0], "todo")
    ]
    r = call(f"{base}/api/requests/{reqs[0]['id']}", cookie=nato)[1]
    events = [(e["kind"], e["text"], e["account"]) for e in r["events"]]
    assert events == [("created", "alerta", None)]
    sync_now(base, nato)
    assert len(call(f"{base}/api/requests", cookie=nato)[1]) == 1  # still open: not again

    # only campaign alerts can be mapped, and only to a kind name
    for bad in ({"unseen": "Outro"}, {"balance": 3}, ["balance"]):
        status, out, _ = call(url, {"open_on": bad}, nato, method="PATCH")
        assert status == 400, bad
    assert call(url, {"open_on": {}}, nato, method="PATCH")[1]["open_on"] == {}
