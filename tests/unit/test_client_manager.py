"""A client's gestor: the one on the team who runs its campaigns ("A, B and C are mine, D, E
and F are Rafael's"). Everyone still sees and works every client; the gestor is what the
screens filter on, and who a new request for that client goes to."""

import sqlite3

import pytest

from pauta.db import Invalid, Store


def person(store, name, disabled=0):
    with store.db() as db:
        return db.execute(
            "INSERT INTO account(name, handle, disabled) VALUES (?,?,?)",
            (name, name.lower(), disabled),
        ).lastrowid


def test_a_client_has_a_gestor_or_none(store):
    pedro = person(store, "Pedro")
    c = store.save_client({"name": "Loja", "manager": pedro})
    assert c["manager"] == pedro and store.clients()[0]["manager"] == pedro
    assert store.save_client({"manager": ""}, c["id"])["manager"] is None
    assert store.save_client({"name": "Sem gestor"})["manager"] is None
    with pytest.raises(Invalid, match="não encontrado"):
        store.save_client({"manager": 999}, c["id"])
    with pytest.raises(Invalid, match="não encontrado"):  # someone who left the team
        store.save_client({"manager": person(store, "Saiu", disabled=1)}, c["id"])


def test_a_new_request_goes_to_the_clients_gestor(store):
    pedro, rafael = person(store, "Pedro"), person(store, "Rafael")
    c = store.save_client({"name": "Loja", "manager": pedro})
    ask = {"client": c["id"], "what": "Campanha"}
    assert store.create_request(ask, rafael)["assignee"] == pedro
    assert store.create_request({**ask, "assignee": rafael}, rafael)["assignee"] == rafael
    other = store.save_client({"name": "Sem gestor"})
    assert store.create_request({**ask, "client": other["id"]}, rafael)["assignee"] is None


def test_a_gestor_who_left_gets_no_new_requests(store):
    pedro = person(store, "Pedro")
    c = store.save_client({"name": "Loja", "manager": pedro})
    with store.db() as db:
        db.execute("UPDATE account SET disabled=1 WHERE id=?", (pedro,))
    assert store.create_request({"client": c["id"], "what": "x"}, None)["assignee"] is None
    assert store.client(c["id"])["manager"] == pedro  # kept, so the screen can say who it was


def test_an_older_file_gets_the_column(tmp_path):
    path = tmp_path / "old.db"
    Store(path)
    db = sqlite3.connect(path)
    db.execute("ALTER TABLE client DROP COLUMN manager")
    db.execute("INSERT INTO client(name) VALUES ('Antigo')")
    db.commit()
    db.close()
    assert Store(path).clients()[0]["manager"] is None
