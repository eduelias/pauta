"""Assignment-aware notifications through HTTP/passkeys and the local push service."""

import pytest
from test_push_api import fake_push as fake_push  # noqa: F401
from test_push_api import news, on
from test_push_api import site as site  # noqa: F401
from test_sellers import seller_access as seller_access  # noqa: F401
from test_sellers import sellers as sellers  # noqa: F401

import pg
from pauta import schema
from pauta.db import Store
from pauta.paths import Paths
from pauta.push import Push
from pauta.scope import Scope, acting
from softpasskey import call


def test_seller_devices_receive_only_assigned_client_news(sellers, fake_push):
    base, admin, staff, cookies, clients, requests = sellers
    endpoints = [fake_push.endpoint(n) for n in ("admin", "staff", "seller-a", "seller-b")]
    for cookie, endpoint in zip((admin, staff, *cookies), endpoints, strict=True):
        on(base, cookie, endpoint)
    status, req, _ = call(
        f"{base}/api/requests", {"client": clients[0]["id"], "what": "Seller request"}, cookies[0]
    )
    assert status == 200, req
    assert sorted(fake_push.wait(2)) == ["admin", "staff"]
    assert (
        call(f"{base}/api/requests/{req['id']}/comments", {"text": "Detail"}, cookies[0])[0] == 200
    )
    assert sorted(fake_push.wait(4)) == ["admin", "admin", "staff", "staff"]
    assert call(f"{base}/api/requests/{req['id']}", {"status": "doing"}, staff, "PATCH")[0] == 200
    assert sorted(fake_push.wait(6)) == ["admin", "admin", "admin", "seller-a", "staff", "staff"]
    assert news(base, cookies[0], endpoints[2])[0]["title"] == "Em andamento · Alpha"
    assert (
        call(f"{base}/api/requests/{requests[1]['id']}/comments", {"text": "Private Beta"}, staff)[
            0
        ]
        == 200
    )
    assert sorted(fake_push.wait(8)).count("seller-b") == 1
    assert "Beta" not in str(news(base, cookies[0], endpoints[2]))
    assert "Alpha" not in str(news(base, cookies[1], endpoints[3]))
    assert len(fake_push.wait(9, seconds=0.1)) == 8


def test_push_http_cannot_read_take_or_remove_another_accounts_device(sellers, fake_push):
    base, admin, staff, cookies, _, _ = sellers
    endpoint = fake_push.endpoint("seller-a")
    on(base, cookies[0], endpoint)
    assert call(f"{base}/api/push", cookie=cookies[0])[0] == 200
    for cookie in (cookies[1], staff, admin):
        assert call(f"{base}/api/push/news", {"endpoint": endpoint}, cookie)[0] == 404
        assert call(f"{base}/api/push", {"endpoint": endpoint}, cookie)[0] == 403
        assert call(f"{base}/api/push/off", {"endpoint": endpoint}, cookie)[0] == 200
    assert news(base, cookies[0], endpoint)
    assert call(f"{base}/api/push/off", {"endpoint": endpoint}, cookies[0])[0] == 200
    on(base, cookies[1], endpoint)  # released devices may be registered by their next user
    assert call(f"{base}/api/push/news", {"endpoint": endpoint}, cookies[0])[0] == 404


@pytest.mark.parametrize(
    "change", ["reassign", "disable", "expire", "unsubscribe", "reuse", "reuse-staff"]
)
def test_delivery_rechecks_each_device_after_a_slow_send(sellers, fake_push, store, change):
    base, admin, staff, cookies, clients, requests = sellers
    # One staff device keeps the worker busy while the other delivery loses access.
    on(base, admin, fake_push.endpoint("blocker"))
    on(base, cookies[0], fake_push.endpoint("seller-a"))
    fake_push.hold()
    try:
        assert (
            call(f"{base}/api/requests/{requests[0]['id']}/comments", {"text": "First"}, staff)[0]
            == 200
        )
        assert fake_push.held.wait(3)
        assert fake_push.wait(1) == ["blocker"]
        # A second event is queued while the first batch is still sending.
        assert (
            call(f"{base}/api/requests/{requests[0]['id']}/comments", {"text": "Queued"}, staff)[0]
            == 200
        )
        aid = call(f"{base}/api/me", cookie=cookies[0])[1]["account"]
        if change == "reassign":
            store.set_client_sellers(clients[0]["id"], {"accounts": [], "expected": [aid]}, 1)
        elif change == "disable":
            pg.set_member(aid, disabled=1)
        elif change == "expire":
            with pg.control() as db:
                db.execute("UPDATE membership SET expires='2000-01-01' WHERE account=?", (aid,))
        else:
            assert (
                call(
                    f"{base}/api/push/off", {"endpoint": fake_push.endpoint("seller-a")}, cookies[0]
                )[0]
                == 200
            )
            if change in ("reuse", "reuse-staff"):
                on(base, cookies[1] if change == "reuse" else admin, fake_push.endpoint("seller-a"))
        if change in ("reassign", "unsubscribe", "reuse", "reuse-staff"):
            status, doc, _ = call(
                f"{base}/api/push/news", {"endpoint": fake_push.endpoint("seller-a")}, cookies[0]
            )
            assert (status == 200 and doc["news"] == []) or status == 404
        else:
            assert (
                call(
                    f"{base}/api/push/news",
                    {"endpoint": fake_push.endpoint("seller-a")},
                    cookies[0],
                )[0]
                == 401
            )
    finally:
        fake_push.release()
    assert fake_push.wait(3, seconds=0.3) == ["blocker", "blocker"]


def test_queued_events_keep_their_own_client_and_actor(sellers, fake_push, store):
    base, admin, staff, cookies, clients, requests = sellers
    on(base, admin, fake_push.endpoint("blocker"))
    on(base, cookies[0], fake_push.endpoint("seller-a"))
    on(base, cookies[1], fake_push.endpoint("seller-b"))
    fake_push.hold()
    try:
        url = f"{base}/api/requests/{requests[0]['id']}/comments"
        assert call(url, {"text": "First"}, staff)[0] == 200
        assert fake_push.held.wait(3)
        assert call(url, {"text": "By A"}, cookies[0])[0] == 200
        url = f"{base}/api/requests/{requests[1]['id']}/comments"
        assert call(url, {"text": "For B"}, staff)[0] == 200
        aid = call(f"{base}/api/me", cookie=cookies[0])[1]["account"]
        bid = call(f"{base}/api/me", cookie=cookies[1])[1]["account"]
        store.set_client_sellers(
            clients[0]["id"], {"accounts": [bid], "expected": [aid], "confirm_history": True}, 1
        )
    finally:
        fake_push.release()
    assert fake_push.wait(4, seconds=0.3) == ["blocker", "blocker", "seller-b"]
    # Already accepted empty pushes read today's access, including fallback/latest news.
    assert news(base, cookies[0], fake_push.endpoint("seller-a")) == []


def test_gone_response_cannot_delete_a_replacement_subscription(sellers, fake_push):
    base, _, staff, cookies, _, requests = sellers
    endpoint = fake_push.endpoint("reused")
    on(base, cookies[0], endpoint)
    fake_push.gone.add("reused")
    fake_push.hold()
    try:
        url = f"{base}/api/requests/{requests[0]['id']}/comments"
        assert call(url, {"text": "First"}, staff)[0] == 200
        assert fake_push.held.wait(3)
        assert call(f"{base}/api/push/off", {"endpoint": endpoint}, cookies[0])[0] == 200
        on(base, cookies[1], endpoint)
    finally:
        fake_push.release()
    fake_push.wait(2, seconds=0.1)
    assert news(base, cookies[1], endpoint)[0]["title"] == "Novo pedido · Beta"


@pytest.mark.parametrize("change", ["disable", "expire"])
def test_queued_staff_devices_are_rechecked_too(sellers, fake_push, change):
    base, admin, staff, cookies, _, requests = sellers
    on(base, admin, fake_push.endpoint("blocker"))
    on(base, staff, fake_push.endpoint("staff"))
    fake_push.hold()
    try:
        url = f"{base}/api/requests/{requests[0]['id']}/comments"
        assert call(url, {"text": "From seller"}, cookies[0])[0] == 200
        assert fake_push.held.wait(3)
        if change == "disable":
            pg.set_member(2, disabled=1)
        else:
            with pg.control() as db:
                db.execute("UPDATE membership SET expires='2000-01-01' WHERE account=2")
    finally:
        fake_push.release()
    assert fake_push.wait(2, seconds=0.2) == ["blocker"]


def test_push_queues_and_targets_stay_in_their_tenant(sellers, fake_push, store):
    base, _, staff, cookies, _, requests = sellers
    on(base, cookies[0], fake_push.endpoint("tenant-one"))
    with store.database.system() as db:
        if not db.execute("SELECT 1 FROM control.tenant WHERE id=2").fetchone():
            schema.add_tenant(db, 2, app="pauta_app")
    other_staff = pg.member("Other tenant", tenant=2)
    with acting(Scope(2, role="system")):
        other = Store(store.database, Paths(store.paths.state, 2))
        other.seed()
        client = other.save_client({"name": "Private tenant"})
        other.push_subscribe(other_staff, fake_push.endpoint("tenant-two"))
        push = Push(other, services=(fake_push.host,), scheme="http")
        other.on_news = push.tell_others
        other.create_request({"client": client["id"], "what": "Private tenant"}, None)
    assert fake_push.wait(1) == ["tenant-two"]
    url = f"{base}/api/requests/{requests[0]['id']}/comments"
    assert call(url, {"text": "Tenant one"}, staff)[0] == 200
    assert fake_push.wait(3, seconds=0.2) == ["tenant-two", "tenant-one"]
    assert "Private tenant" not in str(news(base, cookies[0], fake_push.endpoint("tenant-one")))
