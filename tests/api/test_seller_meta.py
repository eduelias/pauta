"""Seller-triggered Meta reads persist tenant caches without widening the HTTP read."""

import json
import time

import pytest
from test_meta_api import start, through_meta
from test_sellers import seller_access as seller_access  # noqa: F401
from test_sellers import sellers as sellers  # noqa: F401

import pg
from fakemeta import BUSINESS, OTHER_BUSINESS
from pauta import schema
from pauta.scope import Scope, acting
from softpasskey import call


@pytest.fixture()
def meta(meta_on):
    return meta_on


@pytest.mark.parametrize("stale", [False, True])
def test_seller_meta_read_persists_all_accounts_but_returns_only_assigned(
    sellers, store, fake_meta, monkeypatch, stale
):
    base, admin, staff, cookies, clients, _ = sellers
    through_meta(base, start(base, admin))
    store.sync_meta_accounts([{"id": "111", "name": "Alpha"}, {"id": "222", "name": "Beta"}])
    store.link_meta_account("111", clients[0]["id"])
    store.link_meta_account("222", clients[1]["id"])
    if stale:
        assert call(f"{base}/api/campaigns", cookie=admin)[0] == 200
        now = time.time()
        monkeypatch.setattr(time, "time", lambda: now + 601)
    monkeypatch.setitem(fake_meta.accounts[1], "name", "Private refreshed account")

    status, doc, _ = call(f"{base}/api/campaigns", cookie=cookies[0])
    assert status == 200, doc
    assert [c["id"] for c in doc["clients"]] == [clients[0]["id"]]
    assert doc["clients"][0]["accounts"][0]["balance"] is not None
    assert "Padaria" not in json.dumps(doc) and '"222"' not in json.dumps(doc)
    deadline = time.monotonic() + 3
    while (
        store.meta_accounts()[1]["name"] != "Private refreshed account"
        and time.monotonic() < deadline
    ):
        time.sleep(0.01)
    assert [a["name"] for a in store.meta_accounts()] == [
        "Clínica Bem Estar",
        "Private refreshed account",
    ]
    assert len(call(f"{base}/api/campaigns", cookie=staff)[1]["clients"]) == 2
    assert call(f"{base}/api/clients/{clients[1]['id']}", cookie=cookies[0])[0] == 404


@pytest.mark.parametrize("stale", [False, True])
@pytest.mark.parametrize("portfolios", [1, 2])
def test_seller_read_persists_revocation_and_background_refresh(
    sellers, store, fake_meta, monkeypatch, stale, portfolios
):
    base, admin, _, cookies, _, _ = sellers
    through_meta(base, start(base, admin))
    if portfolios == 2:
        fake_meta.business = OTHER_BUSINESS
        through_meta(base, start(base, admin))
    if stale:
        assert call(f"{base}/api/campaigns", cookie=admin)[0] == 200
        now = time.time()
        monkeypatch.setattr(time, "time", lambda: now + 601)
    fake_meta.revoke(BUSINESS)
    status, doc, _ = call(f"{base}/api/campaigns", cookie=cookies[0])
    assert status == 200 and doc["clients"] == [], doc
    deadline = time.monotonic() + 3
    while (
        next(c for c in store.connections() if c["business_id"] == BUSINESS)["state"] != "revoked"
        and time.monotonic() < deadline
    ):
        time.sleep(0.01)
    assert (
        next(c for c in store.connections() if c["business_id"] == BUSINESS)["state"] == "revoked"
    )
    if portfolios == 2:
        assert (
            next(c for c in store.connections() if c["business_id"] == OTHER_BUSINESS)["state"]
            == "ok"
        )
    assert call(f"{base}/api/meta", cookie=cookies[0])[0] == 403


def test_handler_does_not_use_its_meta_client_for_another_known_tenant(sellers, store):
    base, admin, _, cookies, _, _ = sellers
    through_meta(base, start(base, admin))
    with store.database.system() as db:
        if not db.execute("SELECT 1 FROM control.tenant WHERE id=2").fetchone():
            schema.add_tenant(db, 2, app="pauta_app")
        db.execute(
            "INSERT INTO control.tenant_host(host,tenant) VALUES ('other.example',2) "
            "ON CONFLICT(host) DO UPDATE SET tenant=2"
        )
    aid = call(f"{base}/api/me", cookie=cookies[0])[1]["account"]
    with pg.control() as db:
        db.execute("INSERT INTO membership(account,tenant,role) VALUES (?,2,'seller')", (aid,))
    with acting(Scope(2, role="system")):
        store.sync_meta_accounts([{"id": "111", "name": "Other tenant account"}])
    # Until per-tenant service routing exists, a known other host must not use this
    # handler's Meta, push, OneDrive or publishing objects.
    status, _, _ = call(
        f"{base}/api/campaigns", cookie=cookies[0], headers={"Host": "other.example"}
    )
    assert status == 404
    assert call(f"{base}/api/campaigns", cookie=cookies[0])[0] == 200
    with acting(Scope(2, role="system")):
        assert [(a["id"], a["name"]) for a in store.meta_accounts()] == [
            ("111", "Other tenant account")
        ]
