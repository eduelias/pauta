"""Shared fixtures: a fresh database, the passkey layer, and a running server on a free port."""

import pytest

from appserver import serve
from fakegraph import CLIENT, FakeGraph
from fakeinstagram import IG_APP_ID, IG_CONFIG_ID, FakeInstagram, ig_secret
from fakemeta import APP_ID, CONFIG_ID, FakeMeta, secret
from pauta.auth import Auth
from pauta.db import Store
from pauta.instagram import Instagram
from pauta.meta import Meta
from pauta.onedrive import OneDrive
from pauta.paths import Paths
from pauta.scope import Database, Scope, acting
from softpasskey import ORIGIN, RP_ID, SoftPasskey, call, join

pytest_plugins = ["pg"]  # `database`: Postgres with control and tenant 1 (tests/pg.py)


@pytest.fixture()
def store(database, tmp_path, monkeypatch):
    """Tenant 1, empty but for its lists. The test itself runs as tenant 1's system scope, as
    the CLI does; a server it starts answers each request in that request's own scope. The
    CLI's commands open this database too."""
    monkeypatch.setattr(Database, "from_env", classmethod(lambda cls: database))
    with acting(Scope(1, role="system")):
        s = Store(database, Paths(tmp_path))
        s.seed()
        yield s


@pytest.fixture()
def auth(store):
    return Auth(store, enabled=True, rp_id=RP_ID, origins=[ORIGIN])


@pytest.fixture()
def drive(store):
    """Files off (no client id). Tests about files override this with one on the fake Graph."""
    return OneDrive(store.paths)


@pytest.fixture()
def fake():
    """A fake Microsoft login and Graph on localhost (tests/fakegraph.py)."""
    f = FakeGraph()
    yield f
    f.close()


@pytest.fixture()
def drive_on(store, fake):
    """Files on, against the fake Graph, not connected yet."""
    return OneDrive(store.paths, client_id=CLIENT, graph=fake.graph, login=fake.login)


@pytest.fixture()
def meta(store):
    """Meta off (no app id, no secret). Tests about Meta override this with `meta_on`."""
    return Meta(store.paths)


@pytest.fixture()
def fake_meta():
    """A fake Meta login and Graph on localhost (tests/fakemeta.py)."""
    f = FakeMeta()
    yield f
    f.close()


@pytest.fixture()
def meta_on(store, fake_meta):
    """Meta on, against the fake, with the app secret in its file; not connected yet."""
    secret(store.paths)
    return Meta(
        store.paths,
        app_id=APP_ID,
        config_id=CONFIG_ID,
        graph=fake_meta.graph,
        dialog=fake_meta.dialog,
    )


@pytest.fixture()
def ig(store):
    """Publicações off (no Instagram app). Tests about it override this with `ig_on`."""
    return Instagram(store.paths)


@pytest.fixture()
def fake_ig():
    """A fake Instagram login and API on localhost (tests/fakeinstagram.py)."""
    f = FakeInstagram()
    yield f
    f.close()


@pytest.fixture()
def ig_on(store, fake_ig):
    """Publicações on, against the fake, with the app secret in its file; no profile yet.
    The server fixture gives it the address the app answers on."""
    ig_secret(store.paths)
    on = Instagram(
        store.paths,
        app_id=IG_APP_ID,
        config_id=IG_CONFIG_ID,
        dialog=fake_ig.dialog,
        graph=fake_ig.graph,
    )
    on.sleep = lambda _s: None  # a container that isn't ready is asked again at once
    return on


@pytest.fixture()
def site(store, auth, drive, meta, ig):
    httpd = serve(store, auth, drive, meta, ig=ig)
    ig.at(f"http://127.0.0.1:{httpd.server_address[1]}")
    yield f"http://127.0.0.1:{httpd.server_address[1]}", auth, store
    httpd.shutdown()
    httpd.server_close()


@pytest.fixture()
def team(site):
    """Renato (admin, from the CLI invite) and Piero (member, invited by Renato)."""
    base, auth, store = site
    token, _ = auth.create_invite(admin=True)
    nato_key = SoftPasskey()
    status, me, nato = join(base, token, "Renato Lima", nato_key)
    assert status == 200 and me["is_admin"] and me["name"] == "Renato Lima"
    status, inv, _ = call(f"{base}/api/invite", {}, nato)
    assert status == 200 and inv["path"].startswith("/#/entrar/")
    ptoken = inv["path"].rsplit("/", 1)[1]
    info = call(f"{base}/api/invite/{ptoken}")[1]
    assert info == {**info, "admin": False, "uses_left": 1, "invited_by": "Renato Lima"}
    status, me, piero = join(base, ptoken, "Piero", SoftPasskey())
    assert status == 200 and not me["is_admin"]
    return base, nato, piero, nato_key
