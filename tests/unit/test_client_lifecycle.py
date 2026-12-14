"""Client inactivation preserves history and stops new work, reversibly."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

import pg
from fakeinstagram import BUSINESS_ID, IG_ID, USERNAME, jpeg
from pauta.db import Invalid
from pauta.publishing import Posts
from pauta.scope import Denied, Scope, acting


def test_inactivation_preserves_payments_and_work_and_can_be_reversed(store):
    client = store.save_client({"name": "Oficina Horizonte"})
    cid = client["id"]
    request = store.create_request({"client": cid, "what": "Concluir campanha"}, None)
    store.comment(request["id"], "Manter este histórico", None)
    store.add_payment(cid, {"amount": 250, "paid_on": "2026-01-05"}, None)
    before = store.client(cid)

    inactive = store.save_client({"state": "Encerrado"}, cid)
    assert inactive["billing"] is None
    assert inactive["payments"] == before["payments"]
    assert store.finance()["received_total"] == 250
    assert store.finance()["clients"] == []
    assert store.request(request["id"])["events"][-1]["text"] == "Manter este histórico"
    assert store.update_request(request["id"], {"status": "done"}, None)["status"] == "done"
    assert inactive["state_history"][-1]["state"] == "Encerrado"
    assert inactive["state_history"][-1]["at"]

    with pytest.raises(Invalid, match="inativo"):
        store.create_request({"client": cid, "what": "Novo trabalho"}, None)
    with pytest.raises(Invalid, match="Inativar"):
        store.delete_client(cid, with_requests=True)

    active = store.save_client({"state": "Ativo"}, cid)
    assert active["billing"] is not None
    assert active["payments"] == before["payments"]
    assert [event["state"] for event in active["state_history"]] == ["Encerrado", "Ativo"]
    store.save_client({"state": "Ativo"}, cid)
    assert len(store.client(cid)["state_history"]) == 2
    assert store.create_request({"client": cid, "what": "Retomar trabalho"}, None)


def test_staff_cannot_delete_clients_or_rewrite_state_history_in_database(store):
    aid = pg.member("Equipe")
    client = store.save_client({"name": "Loja Horizonte"})
    with acting(Scope(1, aid, "staff")):
        store.save_client({"state": "Encerrado"}, client["id"], aid)
        for sql in (
            "DELETE FROM client",
            "DELETE FROM client_state_event",
            "UPDATE client_state_event SET state='Ativo'",
        ):
            with pytest.raises(Denied), store.db() as db:
                db.execute(sql)
    assert store.client(client["id"])["state_history"][0]["account_name"] == "Equipe"


@pytest.mark.parametrize("operation", ["schedule", "publish"])
def test_inactivation_and_publication_cannot_both_win(store, operation):
    client = store.save_client({"name": "Concorrente"})
    cid = client["id"]
    posts = Posts(store)
    posts.save_connection(
        {"business_id": BUSINESS_ID}, [{"ig_id": IG_ID, "username": USERNAME}], None, None
    )
    posts.assign(IG_ID, cid, None)
    post = posts.create({"ig_id": IG_ID, "media": posts.keep_media(jpeg())["media"]}, None)
    gate = Barrier(2)

    def run(inactivate):
        with acting(Scope(1, role="system")):
            gate.wait(timeout=5)
            try:
                if inactivate:
                    store.save_client({"state": "Encerrado"}, cid)
                elif operation == "schedule":
                    posts.update(post["id"], {"status": "scheduled", "due": "2027-01-05T12:00:00Z"})
                else:
                    assert posts.claim(post["id"])
                return True
            except Invalid:
                return False

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(run, [True, False]))
    assert sorted(results) == [False, True]
    if store.client(cid)["state"] == "Encerrado":
        assert posts.post(post["id"])["status"] == "draft"
    else:
        assert posts.post(post["id"])["status"] == (
            "scheduled" if operation == "schedule" else "publishing"
        )
