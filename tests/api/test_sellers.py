"""Seller HTTP journeys; onboarding stays closed outside these synthetic tests."""

import pytest
from test_files import connect, get, upload
from test_publishing_api import follow
from test_publishing_api import get as media_get
from test_publishing_api import upload as media_upload

import pg
from fakeinstagram import jpeg
from pauta import auth as auth_module
from pauta.publishing import Posts
from pauta.routes import META_DOWN
from pauta.server import make_handler
from seller_routes import ADMIN, INVENTORY, RAW, REFUSED, path
from softpasskey import SoftPasskey, call, join, login


def test_seller_invites_are_closed_by_default(team):
    base, admin, _, _ = team
    status, _, _ = call(f"{base}/api/invite", {"role": "seller"}, admin)
    assert status == 400


@pytest.fixture()
def seller_access(monkeypatch):
    monkeypatch.setattr(auth_module, "SELLERS_ENABLED", True)


def invite_seller(base, admin, name):
    status, invite, _ = call(f"{base}/api/invite", {"role": "seller"}, admin)
    assert status == 200, invite
    token = invite["path"].rsplit("/", 1)[1]
    assert call(f"{base}/api/invite/{token}")[1]["role"] == "seller"
    key = SoftPasskey()
    status, me, cookie = join(base, token, name, key)
    assert status == 200, me
    assert me["is_seller"] and not me["is_admin"] and me["role"] == "seller"
    assert join(base, token, "Reused", SoftPasskey())[0] == 400
    return me, cookie, key


def test_admin_invites_seller_who_can_join_and_sign_in(team, seller_access):
    base, admin, staff, _ = team
    assert call(f"{base}/api/invite", {"role": "seller"}, staff)[0] == 403
    for role in ("system", "owner", "", None, [], 1):
        assert call(f"{base}/api/invite", {"role": role}, admin)[0] == 400
    assert call(f"{base}/api/invite", {"role": "seller", "admin": True}, admin)[0] == 400
    me, cookie, key = invite_seller(base, admin, "Seller A")
    assert call(f"{base}/api/me", cookie=cookie)[1]["is_seller"]
    assert call(f"{base}/api/clients", cookie=cookie)[1] == []
    assert call(f"{base}/api/requests", cookie=cookie)[1] == []
    status, signed_in, _ = login(base, key)
    assert status == 200 and signed_in["account"] == me["account"]
    assert signed_in["is_seller"]
    assert not call(f"{base}/api/me", cookie=staff)[1]["is_seller"]


def test_closing_gate_rejects_sessions_login_invites_and_pending_registration(
    team, seller_access, monkeypatch
):
    base, admin, _, _ = team
    _, cookie, key = invite_seller(base, admin, "Seller A")
    invite = call(f"{base}/api/invite", {"role": "seller"}, admin)[1]
    token = invite["path"].rsplit("/", 1)[1]
    opts = call(f"{base}/api/passkey/register/options", {"invite": token, "name": "Seller B"})[1]
    monkeypatch.setattr(auth_module, "SELLERS_ENABLED", False)
    assert not call(f"{base}/api/me", cookie=cookie)[1]["logged_in"]
    assert call(f"{base}/api/clients", cookie=cookie)[0] == 401
    assert login(base, key)[0] == 400
    assert call(f"{base}/api/invite/{token}")[0] == 404
    assert join(base, token, "Seller B", SoftPasskey())[0] == 400
    assert (
        call(
            f"{base}/api/passkey/register/verify",
            {"flow": opts["flow"], "credential": SoftPasskey().create(opts["options"])},
        )[0]
        == 400
    )
    monkeypatch.setattr(auth_module, "SELLERS_ENABLED", True)
    assert call(f"{base}/api/invite/{token}")[1]["uses_left"] == 1


def test_seller_cannot_be_promoted_to_admin(team, seller_access):
    base, admin, _, _ = team
    me, cookie, _ = invite_seller(base, admin, "Seller A")
    assert call(f"{base}/api/members/{me['account']}", {"is_admin": True}, admin, "PATCH")[0] == 400
    assert not call(f"{base}/api/me", cookie=cookie)[1]["is_admin"]


def test_first_member_cannot_join_as_seller(site, seller_access):
    base, auth, _ = site
    token, _ = auth.create_invite(role="seller")
    assert join(base, token, "Seller first", SoftPasskey())[0] == 400
    assert auth.invite_info(token)["uses_left"] == 1
    with pg.control() as db:
        assert db.execute("SELECT count(*) FROM membership").fetchone()[0] == 0


@pytest.fixture()
def sellers(team, site, seller_access):
    base, admin, staff, _ = team
    _, _, store = site
    a, ac, _ = invite_seller(base, admin, "Seller A")
    b, bc, _ = invite_seller(base, admin, "Seller B")
    clients = [store.save_client({"name": name}) for name in ("Alpha", "Beta", "House")]
    requests = [store.create_request({"client": c["id"], "what": c["name"]}, None) for c in clients]
    store.comment(requests[0]["id"], "Before assignment", None)
    with store.db() as db:
        db.executemany(
            "INSERT INTO assignment(account,client) VALUES (?,?)",
            [(a["account"], clients[0]["id"]), (b["account"], clients[1]["id"])],
        )
    return base, admin, staff, (ac, bc), clients, requests


def test_seller_boot_lists_and_request_journey(sellers):
    base, _, staff, cookies, clients, requests = sellers
    for i, cookie in enumerate(cookies):
        status, boot, _ = call(f"{base}/api/boot", cookie=cookie)
        assert status == 200 and boot["me"]["is_seller"]
        assert not boot["finance"]["visible"] and "amount" not in boot["finance"]
        assert {m["name"] for m in boot["members"]} == {"Renato Lima", "Piero", f"Seller {'AB'[i]}"}
        assert [c["id"] for c in call(f"{base}/api/clients", cookie=cookie)[1]] == [
            clients[i]["id"]
        ]
        assert [r["id"] for r in call(f"{base}/api/requests", cookie=cookie)[1]] == [
            requests[i]["id"]
        ]
    cookie = cookies[0]
    history = call(f"{base}/api/requests/{requests[0]['id']}", cookie=cookie)[1]
    assert history["events"][-1]["text"] == "Before assignment"
    status, client, _ = call(f"{base}/api/clients", {"name": "New seller client"}, cookie)
    assert status == 200 and client["billed"] == 0 and client["billing"] is None
    status, request, _ = call(
        f"{base}/api/requests", {"client": client["id"], "what": "New"}, cookie
    )
    assert status == 200 and request["status"] == "todo", request
    url = f"{base}/api/requests/{request['id']}"
    assert call(url, {"what": "Briefing"}, cookie, "PATCH")[0] == 200
    assert call(f"{url}/comments", {"text": "More detail"}, cookie)[0] == 200
    assert call(url, {"status": "doing"}, staff, "PATCH")[0] == 200
    before = call(url, cookie=staff)[1]
    for change in ({"what": "Too late"}, {"status": "done"}, {"assignee": 2}):
        assert call(url, change, cookie, "PATCH")[0] == 403
    assert call(url, cookie=staff)[1] == before
    assert call(f"{url}/comments", {"text": "After start"}, cookie)[0] == 403
    assert call(url, cookie=staff)[1] == before
    assert call(url, {"status": "done"}, staff, "PATCH")[0] == 200
    assert call(url, cookie=cookie)[1]["status"] == "done"
    assert len(call(f"{base}/api/clients", cookie=staff)[1]) == 4


def test_route_inventory_is_complete(store, auth, drive, meta, ig):
    handler = make_handler(store, auth, drive=drive, meta=meta, ig=ig)
    assert len(INVENTORY) == len(set(INVENTORY))
    assert set(handler.route_inventory) == set(INVENTORY)


def test_staff_controls_lifecycle_sellers_keep_only_assigned_history(sellers):
    base, _, staff, cookies, clients, _ = sellers
    url = f"{base}/api/clients/{clients[0]['id']}"
    assert call(url, {"state": "Encerrado"}, cookies[0], "PATCH")[0] == 403
    status, inactive, _ = call(url, {"state": "Encerrado"}, staff, "PATCH")
    assert status == 200 and inactive["billing"] is None
    status, own, _ = call(url, cookie=cookies[0])
    assert status == 200 and own["requests"] and own["state_history"]
    assert own["payments"] == [] and own["billing"] is None
    assert call(url, cookie=cookies[1])[0] == 404
    assert call(url, {"state": "Ativo"}, cookies[0], "PATCH")[0] == 403
    assert (
        call(f"{base}/api/requests", {"client": clients[0]["id"], "what": "New"}, cookies[0])[0]
        == 400
    )
    assert call(url, {"state": "Ativo"}, staff, "PATCH")[0] == 200
    assert (
        call(f"{base}/api/requests", {"client": clients[0]["id"], "what": "New"}, cookies[0])[0]
        == 200
    )


def test_sellers_cannot_use_staff_or_deferred_routes(sellers):
    base, _, _, cookies, _, _ = sellers
    for cookie in cookies:
        for method, pattern in ADMIN + REFUSED + RAW:
            status, doc, _ = call(f"{base}{path(pattern)}", {}, cookie, method)
            assert status == 403, (method, pattern, status, doc)


def test_other_and_house_records_look_absent_and_cannot_change(sellers):
    base, _, staff, cookies, clients, requests = sellers
    for i, cookie in enumerate(cookies):
        for j in (1 - i, 2):
            for kind, record, changes in (
                ("clients", clients[j], {"name": "Injected"}),
                ("requests", requests[j], {"what": "Injected"}),
            ):
                url = f"{base}/api/{kind}/{record['id']}"
                absent = f"{base}/api/{kind}/999999"
                before = call(url, cookie=staff)[1]
                assert call(url, cookie=cookie)[:2] == call(absent, cookie=cookie)[:2]
                assert call(url, cookie=cookie)[0] == 404
                assert (
                    call(url, changes, cookie, "PATCH")[:2]
                    == call(absent, changes, cookie, "PATCH")[:2]
                )
                if kind == "requests":
                    assert call(f"{url}/comments", {"text": "Injected"}, cookie)[0] == 404
                assert call(url, cookie=staff)[1] == before


def test_campaign_reads_are_scoped_and_sync_errors_are_neutral(sellers, store, meta):
    base, _, staff, cookies, clients, _ = sellers
    campaigns = []
    with store.db() as db:
        for c in clients:
            campaigns.append(
                db.execute(
                    "INSERT INTO campaign(client,name,state) VALUES (?,?,'active') RETURNING id",
                    (c["id"], c["name"]),
                ).fetchone()[0]
            )
    meta.sync_error = "Private portfolio Beta failed"
    for i, cookie in enumerate(cookies):
        for route in ("/api/campaigns", "/api/campaigns/overview"):
            status, doc, _ = call(f"{base}{route}", cookie=cookie)
            assert status == 200, doc
            assert doc["sync_error"] == META_DOWN
            assert [c["id"] for c in doc["clients"]] == [clients[i]["id"]]
        assert call(f"{base}/api/campaigns/{campaigns[i]}", cookie=cookie)[0] == 200
        for j in (1 - i, 2):
            assert call(f"{base}/api/campaigns/{campaigns[j]}", cookie=cookie)[0] == 404
            assert call(f"{base}/api/clients/{clients[j]['id']}/meta", cookie=cookie)[0] == 404
    assert len(call(f"{base}/api/campaigns", cookie=staff)[1]["clients"]) == 3


@pytest.fixture()
def ig(ig_on):
    return ig_on


def test_post_media_requires_visible_post_and_writes_never_touch_disk_or_instagram(
    sellers, store, fake_ig
):
    base, admin, staff, cookies, clients, _ = sellers
    posts = Posts(store)
    tokens = []
    for c in clients:
        token = posts.keep_media(jpeg())["media"]
        tokens.append(token)
        with store.db() as db:
            db.execute(
                "INSERT INTO post(client,media,caption) VALUES (?,?,?)", (c["id"], token, c["name"])
            )
    orphan = posts.keep_media(jpeg())["media"]
    for i, cookie in enumerate(cookies):
        status, doc, _ = call(f"{base}/api/publishing", cookie=cookie)
        assert status == 200 and [p["client"] for p in doc["posts"]] == [clients[i]["id"]]
        assert doc["connections"] == []
        assert media_get(f"{base}/api/posts/media/{tokens[i]}", cookie)[0] == 200
        for token in (tokens[1 - i], tokens[2], orphan, "x" * 32):
            status, _, body = media_get(f"{base}/api/posts/media/{token}", cookie)
            assert status == 404, (status, body)
        before = set(store.paths.media.iterdir())
        assert media_upload(base, cookie)[0] == 403
        assert set(store.paths.media.iterdir()) == before
        for method, route in (
            ("POST", "/api/posts"),
            ("PATCH", "/api/posts/1"),
            ("DELETE", "/api/posts/1"),
            ("POST", "/api/posts/1/publish"),
        ):
            assert call(f"{base}{route}", {"media": tokens[i]}, cookie, method)[0] == 403
    # Staff's unsaved upload preview still works; it has no post row yet.
    assert media_get(f"{base}/api/posts/media/{orphan}", staff)[0] == 200
    assert len(call(f"{base}/api/publishing", cookie=admin)[1]["posts"]) == 3
    assert not fake_ig.containers


@pytest.fixture()
def drive(drive_on):
    return drive_on


def test_file_reads_require_assignment_and_deferred_writes_leave_graph_untouched(
    sellers, fake, store
):
    base, admin, staff, cookies, _, requests = sellers
    connect(base, admin, fake)
    files = []
    for r in requests:
        status, doc, _ = upload(base, r["id"], "brief.png", b"file-bytes", staff)
        assert status == 200
        files.append(doc["files"][0])
    for i, cookie in enumerate(cookies):
        assert get(f"{base}/api/files/{files[i]['id']}", cookie)[:2] == (200, b"file-bytes")
        for j in (1 - i, 2):
            for suffix in ("", "/thumb"):
                assert get(f"{base}/api/files/{files[j]['id']}{suffix}", cookie)[0] == 404
        before = dict(fake.items)
        assert upload(base, requests[i]["id"], "new.png", b"new", cookie)[0] == 403
        assert call(f"{base}/api/files/{files[i]['id']}", cookie=cookie, method="DELETE")[0] == 403
        assert call(f"{base}/api/requests/{requests[i]['id']}/share", {}, cookie)[0] == 403
        assert fake.items == before
        assert call(f"{base}/api/requests/{requests[i]['id']}", cookie=staff)[1]["files"] == [
            files[i]
        ]


def test_closed_gate_blocks_every_member_route_even_with_an_existing_cookie(sellers, monkeypatch):
    base, _, _, cookies, _, _ = sellers
    monkeypatch.setattr(auth_module, "SELLERS_ENABLED", False)
    for method, pattern, access, _ in INVENTORY:
        if access == "open":
            continue
        status, doc, _ = call(f"{base}{path(pattern)}", {}, cookies[0], method)
        assert status == 401, (method, pattern, status, doc)


def test_seller_profile_and_passkeys_cannot_modify_another_account(sellers):
    base, admin, _, (a, b), _, _ = sellers
    before = call(f"{base}/api/me", cookie=b)[1]
    own = call(f"{base}/api/me/passkeys", cookie=a)[1][0]["id"]
    other = call(f"{base}/api/me/passkeys", cookie=b)[1][0]["id"]
    admin_key = call(f"{base}/api/me/passkeys", cookie=admin)[1][0]["id"]
    assert (
        call(
            f"{base}/api/me",
            {
                "name": "Seller renamed",
                "account": before["account"],
                "role": "staff",
                "is_admin": True,
            },
            a,
            "PATCH",
        )[0]
        == 200
    )
    me = call(f"{base}/api/me", cookie=a)[1]
    assert me["is_seller"] and not me["is_admin"] and me["name"] == "Seller renamed"
    assert call(f"{base}/api/me", cookie=b)[1] == before
    assert call(f"{base}/api/me/passkeys/{own}", {"label": "Phone"}, a, "PATCH")[0] == 200
    for credential in (other, admin_key, "x" * 32):
        for method in ("PATCH", "DELETE"):
            assert (
                call(f"{base}/api/me/passkeys/{credential}", {"label": "Changed"}, a, method)[0]
                == 404
            )
    assert call(f"{base}/api/me/passkeys/{own}", cookie=a, method="DELETE")[0] == 400
    assert call(f"{base}/api/me/move", {}, a)[0] == 200
    assert call(f"{base}/api/move", {}, a)[0] == 400  # no domain move configured
    assert call(f"{base}/api/logout", {}, a)[0] == 200
    assert call(f"{base}/api/clients", cookie=a)[0] == 401
    assert call(f"{base}/api/clients", cookie=b)[0] == 200


def test_public_routes_require_their_own_tokens_not_seller_membership(sellers, store):
    base, _, _, (a, _), clients, _ = sellers
    with store.db() as db:
        cid = db.execute(
            "INSERT INTO campaign(client,name) VALUES (?,?) RETURNING id",
            (clients[1]["id"], "Beta campaign"),
        ).fetchone()[0]
    link = store.create_report_link(cid, "2026-01-01", "2026-01-02", ["spend"], None)
    # Intentionally public: possession of a valid report token grants this report.
    # Reassignment revocation remains a product decision, not an implicit seller rule.
    for cookie in (None, a):
        for prefix in ("/api/r/", "/r/"):
            assert media_get(f"{base}{prefix}{link['token']}", cookie)[0] == 200
            assert media_get(f"{base}{prefix}{'x' * 32}", cookie)[0] == 404
        assert media_get(f"{base}/api/media/{'x' * 32}.jpg", cookie)[0] == 404
        assert call(f"{base}/api/move/{'x' * 32}", cookie=cookie)[0] == 404
        for provider in ("meta", "instagram"):
            # Invalid OAuth state redirects to the error screen; it cannot connect anything.
            status, target = follow(
                f"{base}/api/{provider}/callback?state=unknown&code=unknown", cookie
            )
            assert status == 302 and "erro" in target


def test_assignment_removal_and_membership_disable_take_effect_on_next_request(sellers, store):
    base, admin, _, (a, b), clients, requests = sellers
    with store.db() as db:
        db.execute("DELETE FROM assignment WHERE client=?", (clients[0]["id"],))
    assert call(f"{base}/api/clients", cookie=a)[1] == []
    assert call(f"{base}/api/requests/{requests[0]['id']}", cookie=a)[0] == 404
    aid = call(f"{base}/api/me", cookie=a)[1]["account"]
    assert call(f"{base}/api/members/{aid}", {"disabled": True}, admin, "PATCH")[0] == 200
    assert call(f"{base}/api/boot", cookie=a)[0] == 401
    assert call(f"{base}/api/boot", cookie=b)[0] == 200


def test_seller_reference_never_claims_a_new_meta_account(sellers, store):
    base, _, _, (a, _), clients, _ = sellers
    assert (
        call(f"{base}/api/clients/{clients[0]['id']}", {"ad_account": "act_123"}, a, "PATCH")[0]
        == 200
    )
    store.sync_meta_accounts([{"id": "123", "name": "Private account"}])
    assert store.meta_accounts()[0]["client"] is None
    assert call(f"{base}/api/clients/{clients[0]['id']}", cookie=a)[1]["meta_accounts"] == []


def test_staff_assigns_full_history_and_transfer_revokes_public_links(sellers, store):
    base, _, staff, (a, b), clients, requests = sellers
    aid = call(f"{base}/api/me", cookie=a)[1]["account"]
    bid = call(f"{base}/api/me", cookie=b)[1]["account"]
    cid = clients[2]["id"]
    url = f"{base}/api/clients/{cid}/sellers"
    status, access, _ = call(url, cookie=staff)
    assert status == 200 and access["assigned"] == []
    assert {s["id"] for s in access["available"]} == {aid, bid}
    body = {"accounts": [aid], "expected": [], "confirm_history": True}
    assert call(url, {**body, "confirm_history": False}, staff, "PUT")[0] == 400
    assert call(url, body, staff, "PUT")[0] == 200
    assert call(f"{base}/api/requests/{requests[2]['id']}", cookie=a)[0] == 200
    assert call(f"{base}/api/requests/{requests[2]['id']}", cookie=b)[0] == 404
    with store.db() as db:
        kid = db.execute(
            "INSERT INTO campaign(client,name) VALUES (?,?) RETURNING id", (cid, "House history")
        ).fetchone()[0]
    link = store.create_report_link(kid, "2026-01-01", "2026-01-02", ["spend"], None)
    # Idempotence and adding another seller do not revoke anyone's access.
    assert call(url, {**body, "expected": [aid]}, staff, "PUT")[0] == 200
    assert call(f"{base}/api/r/{link['token']}")[0] == 200
    assert call(url, {**body, "accounts": [aid, bid], "expected": [aid]}, staff, "PUT")[0] == 200
    assert call(f"{base}/api/r/{link['token']}")[0] == 200
    # A stale form cannot silently replace a newer assignment.
    assert call(url, {**body, "accounts": [bid], "expected": [aid]}, staff, "PUT")[0] == 400
    status, changed, _ = call(
        url, {**body, "accounts": [bid], "expected": [aid, bid]}, staff, "PUT"
    )
    assert status == 200 and [s["id"] for s in changed["assigned"]] == [bid]
    assert call(f"{base}/api/requests/{requests[2]['id']}", cookie=a)[0] == 404
    assert call(f"{base}/api/requests/{requests[2]['id']}", cookie=b)[0] == 200
    assert call(f"{base}/api/r/{link['token']}")[0] == 404
    fresh = store.create_report_link(kid, "2026-01-01", "2026-01-02", ["spend"], None)
    assert fresh["token"] != link["token"]
    assert call(url, {"accounts": [], "expected": [bid]}, staff, "PUT")[0] == 200
    assert call(f"{base}/api/r/{fresh['token']}")[0] == 404


def test_assignment_rejects_sellers_invalid_members_and_unconfirmed_history(sellers):
    base, admin, staff, (a, b), clients, _ = sellers
    aid = call(f"{base}/api/me", cookie=a)[1]["account"]
    bid = call(f"{base}/api/me", cookie=b)[1]["account"]
    sid = call(f"{base}/api/me", cookie=staff)[1]["account"]
    url = f"{base}/api/clients/{clients[0]['id']}/sellers"
    body = {"accounts": [bid], "expected": [aid], "confirm_history": True}
    for cookie in (a, b):
        assert call(url, cookie=cookie)[0] == 403
        assert call(url, body, cookie, "PUT")[0] == 403
    for bad in ([sid], [999999], [True], ["3"], [bid, bid], "3", None):
        assert call(url, {**body, "accounts": bad}, staff, "PUT")[0] == 400
    assert call(f"{base}/api/members/{bid}", {"disabled": True}, admin, "PATCH")[0] == 200
    assert call(url, body, staff, "PUT")[0] == 400
    assert [s["id"] for s in call(url, cookie=staff)[1]["assigned"]] == [aid]
    assert call(f"{base}/api/clients/999999/sellers", cookie=staff)[0] == 404


def test_staff_links_available_meta_account_with_all_history_and_unlinks_safely(sellers, store):
    base, admin, staff, (a, b), clients, requests = sellers
    store.sync_meta_accounts(
        [{"id": "123", "name": "Alpha Ads"}, {"id": "456", "name": "Beta Ads"}]
    )
    store.link_meta_account("456", clients[1]["id"])
    with store.db() as db:
        kid = db.execute(
            "INSERT INTO campaign(client,account_id,meta_id,name,request,state) "
            "VALUES (?,'123','123456','Old campaign',?,'ended') RETURNING id",
            (clients[1]["id"], requests[1]["id"]),
        ).fetchone()[0]
        db.execute(
            "INSERT INTO insight(meta_id,day,spend_cents,fetched) "
            "VALUES ('123456','2026-01-01',123,'now')"
        )
    link = store.create_report_link(kid, "2026-01-01", "2026-01-02", ["spend"], None)
    url = f"{base}/api/clients/{clients[0]['id']}/meta-accounts"
    status, doc, _ = call(url, cookie=staff)
    assert status == 200 and doc["linked"] == []
    assert [r["id"] for r in doc["available"]] == ["123"]
    for cookie in (a, b):
        assert call(url, cookie=cookie)[0] == 403
        assert (
            call(f"{url}/123", {"linked": True, "confirm_history": True}, cookie, "PUT")[0] == 403
        )
    assert call(f"{url}/123", {"linked": True}, staff, "PUT")[0] == 400
    assert call(f"{url}/456", {"linked": True, "confirm_history": True}, staff, "PUT")[0] == 400
    assert call(f"{url}/123", {"linked": True, "confirm_history": True}, staff, "PUT")[0] == 200
    mine = call(f"{base}/api/campaigns/{kid}?since=2026-01-01&until=2026-01-02", cookie=a)
    assert mine[0] == 200 and mine[1]["campaign"]["spend_cents"] == 123
    assert mine[1]["campaign"]["request"] is None
    assert call(f"{base}/api/campaigns/{kid}", cookie=b)[0] == 404
    assert call(f"{base}/api/r/{link['token']}")[0] == 404
    fresh = store.create_report_link(kid, "2026-01-01", "2026-01-02", ["spend"], None)
    # Repeating the current link preserves newly created links and the campaign history.
    assert call(f"{url}/123", {"linked": True, "confirm_history": True}, staff, "PUT")[0] == 200
    assert call(f"{base}/api/r/{fresh['token']}")[0] == 200
    assert call(f"{url}/123", {"linked": False}, staff, "PUT")[0] == 200
    assert call(f"{base}/api/campaigns/{kid}", cookie=a)[0] == 404
    assert call(f"{base}/api/r/{fresh['token']}")[0] == 404
    # The old admin action must use the same historical association rules.
    assert (
        call(f"{base}/api/meta/accounts/123", {"client": clients[1]["id"]}, admin, "PATCH")[0]
        == 200
    )
    assert call(f"{base}/api/campaigns/{kid}", cookie=b)[0] == 200
    assert call(f"{base}/api/meta/connect", {}, staff)[0] == 403
