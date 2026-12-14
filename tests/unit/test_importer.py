"""`pauta import-sqlite` (goal 10, "The cut-over"): release 1.19's SQLite file arrives whole in
an empty database as tenant 1, every row with its id, checked table by table before it is
committed; or nothing arrives at all."""

import collections
import hashlib
import os
import sqlite3
from pathlib import Path

import psycopg
import pytest

from pauta import cli, importer, schema
from pauta.db import Store
from pauta.paths import Paths
from pauta.scope import Database, Scope, acting

LAYOUT = Path(__file__).parents[1] / "sqlite_18.sql"
KEY = bytes(range(256))  # a public key with every byte value, 0 among them

# One or more rows in every table, with what a real file holds: gaps in the ids, NULLs,
# accents, quotes and placeholders in text, fractions, a blob, a move link, a disabled person.
ROWS = [
    ("meta", {"key": "schema", "value": "18"}),
    ("meta", {"key": "reload", "value": "1.17.0"}),
    (
        "account",
        dict(
            id=1,
            name="Edu",
            handle="h1",
            email="edu@example.com",
            is_admin=1,
            session_gen=3,
            created="2025-01-01 10:00:00",
        ),
    ),
    ("account", dict(id=2, name="Ana Conceição", handle="h2", disabled=1, start="#/pedidos")),
    ("account", dict(id=5, name="Bia", handle="h5")),
    # made in this order: the order they were made in is not the order of their ids
    (
        "passkey",
        dict(
            id="zz",
            account=1,
            public_key=KEY,
            sign_count=7,
            transports="internal,hybrid",
            rp_id="pauta.cc",
            label="iPhone",
        ),
    ),
    ("passkey", dict(id="aa", account=1, public_key=b"\x01", last_used="2025-02-01 00:00:00")),
    (
        "invite",
        dict(token_hash="i1", admin=1, max_uses=3, uses=1, expires=1767225600.5, created_by=1),
    ),
    ("invite", dict(token_hash="m1", max_uses=1, expires=1767225600.0, created_by=1, account=5)),
    ("client", dict(id=3, name="Ótica Ação", segment="Varejo", billed=0, since="2025-01-01")),
    ("client", dict(id=4, name="Padaria", notes="linha 1\nlinha 2 'aspas' %s ? \\N")),
    ("client", dict(id=8, name="Acao")),  # one name with "Ótica Ação"? no: other letters
    (
        "request",
        dict(
            id=10,
            client=3,
            what="Campanha",
            budget=1500.5,
            assignee=1,
            created_by=2,
            due="2025-03-01",
        ),
    ),
    ("request", dict(id=11, client=4, what="Sem verba")),
    ("event", dict(id=1, request=10, account=1, kind="created")),
    ("event", dict(id=2, request=10, kind="comment", text="ok")),
    (
        "file",
        dict(id=1, request=10, item="ITEM1", name="a.png", size=123, mime="image/png", account=1),
    ),
    ("option", dict(list="kind", value="Tráfego", pos=0)),
    ("setting", dict(key="due_days", value="7")),
    ("billing", dict(id=1, client=3, cents=150000, started="2025-01-01", created_by=1)),
    (
        "payment",
        dict(
            id=1,
            client=3,
            billing=1,
            paid_on="2025-01-05",
            cents=150000,
            method="pix",
            recorded_by=1,
            voided_by=1,
            voided_at="2025-01-06 00:00:00",
        ),
    ),
    ("meta_account", dict(account_id="act_1", name="Conta", status=1, client=3, business_id="b1")),
    (
        "campaign",
        dict(
            id=7,
            client=3,
            account_id="act_1",
            meta_id="m7",
            name="C",
            request=10,
            every_days=7,
            created_by=1,
            daily_budget_cents=5000,
        ),
    ),
    ("review", {"id": 1, "campaign": 7, "on": "2025-02-01", "account": 1, "snapshot": "{}"}),
    (
        "insight",
        dict(
            meta_id="m7",
            day="2025-02-01",
            spend_cents=999,
            impressions=10,
            reach=8,
            link_clicks=1,
            actions='{"lead": 2}',
            fetched="2025-02-02 00:00:00",
            results=2,
        ),
    ),
    (
        "meta_connection",
        dict(
            business_id="b1",
            connected_by=1,
            connected_at="2025-01-01 00:00:00",
            last_sync="2025-02-02",
        ),
    ),
    ("meta_log", dict(id=1, account=1, kind="connect", business_id="b1")),
    ("usage", dict(id=1, at="2025-02-01 00:00:00", account=99, event="screen", screen="painel")),
    (
        "report_link",
        dict(token="r2", campaign=7, since="2025-01-01", until="2025-01-31", expires="2026-01-01"),
    ),
    (
        "report_link",
        dict(
            token="r1",
            campaign=7,
            since="2025-02-01",
            until="2025-02-28",
            reach=50,
            expires="2026-01-01",
            revoked="2025-03-01",
        ),
    ),
    ("push_sub", dict(id=1, account=1, endpoint="https://push.example/1", seen=1)),
    (
        "post",
        dict(
            id=1,
            client=3,
            media="a.jpg",
            width=1080,
            height=1080,
            account=1,
            due="2025-03-01 12:00:00",
        ),
    ),
    ("ig_connection", dict(business_id="b1", connected_by=1, connected_at="2025-01-01 00:00:00")),
    ("ig_account", dict(ig_id="ig1", username="otica", business_id="b1", client=3)),
]
COUNTS = collections.Counter(table for table, _ in ROWS)
HOSTS = ["App.Pauta.cc"]


def build(path: Path, *extra: str) -> Path:
    """A file as release 1.19 leaves it, then `extra` statements on top."""
    db = sqlite3.connect(path)
    with db:
        db.executescript(LAYOUT.read_text())
        for table, row in ROWS:
            cols = ", ".join(f'"{c}"' for c in row)
            marks = ", ".join("?" * len(row))
            db.execute(f"INSERT INTO {table}({cols}) VALUES ({marks})", tuple(row.values()))
        for sql in extra:
            db.execute(sql)
    db.close()
    return path


@pytest.fixture()
def sqlite_file(tmp_path):
    return build(tmp_path / "pauta.db")


def system(database: Database):
    conn = database.system()
    conn.autocommit = True
    return conn


def nothing_there(database: Database) -> bool:
    with system(database) as conn:
        return conn.execute("SELECT to_regnamespace('control') IS NULL").fetchone()[0]


def test_every_row_arrives_with_its_id(sqlite_file, empty_database, tmp_path):
    before = hashlib.sha256(sqlite_file.read_bytes()).hexdigest()
    assert importer.import_sqlite(sqlite_file, empty_database, HOSTS) == dict(COUNTS)
    assert hashlib.sha256(sqlite_file.read_bytes()).hexdigest() == before  # kept, untouched

    with system(empty_database) as conn:
        q = lambda sql: conn.execute(sql).fetchall()  # noqa: E731
        assert q("SELECT host, tenant FROM control.tenant_host") == [("app.pauta.cc", 1)]
        # every account a staff member of tenant 1; admin and disabled are the membership's
        assert q(
            "SELECT account, tenant, role, is_admin, disabled, expires FROM control.membership "
            "ORDER BY account"
        ) == [(1, 1, "staff", 1, 0, None), (2, 1, "staff", 0, 1, None), (5, 1, "staff", 0, 0, None)]
        assert q("SELECT token_hash, tenant, role, account FROM control.invite ORDER BY 1") == [
            ("i1", 1, "staff", None),
            ("m1", 1, "staff", 5),
        ]
        # the order they were made in, which SQLite's rowid kept
        assert q("SELECT id FROM control.passkey ORDER BY seq") == [("zz",), ("aa",)]
        assert q("SELECT public_key FROM control.passkey WHERE id='zz'") == [(KEY,)]
        assert q("SELECT token FROM t1.report_link ORDER BY seq") == [("r2",), ("r1",)]
        # the next id of every table comes after the copied ones
        identities = q(
            "SELECT format('%I.%I', table_schema, table_name), column_name "
            "FROM information_schema.columns WHERE is_identity = 'YES' "
            "AND identity_generation = 'BY DEFAULT' AND table_schema IN ('control', 't1')"
        )
        assert len(identities) > 10
        for table, column in identities:
            top, following = conn.execute(
                f"SELECT coalesce(max({column}), 0), "
                f"nextval(pg_get_serial_sequence('{table}', '{column}')) FROM {table}"
            ).fetchone()
            assert following > top, table

    # and the app reads it, as tenant 1's staff
    with acting(Scope(1, account=1, role="staff")):
        store = Store(empty_database, Paths(tmp_path / "files"))
        assert [c["name"] for c in store.clients()] == ["Acao", "Ótica Ação", "Padaria"]
        assert [(m["name"], m["is_admin"]) for m in store.members()][:1] == [("Edu", 1)]
        assert store.request(10)["budget"] == 1500.5


def test_a_database_that_is_not_empty_is_refused(sqlite_file, empty_database):
    importer.import_sqlite(sqlite_file, empty_database, HOSTS)
    with pytest.raises(importer.Refused, match="already has tenant 1"):
        importer.import_sqlite(sqlite_file, empty_database, ["other.example"])
    with system(empty_database) as conn:
        assert conn.execute("SELECT count(*) FROM control.tenant_host").fetchone()[0] == 1


def test_a_database_with_the_layout_and_no_tenant_is_empty(sqlite_file, empty_database):
    """`pauta migrate` without --host, as provisioning may run it first."""
    with system(empty_database) as conn:
        schema.migrate(conn, app=empty_database.app_login)
    assert importer.import_sqlite(sqlite_file, empty_database, HOSTS) == dict(COUNTS)


@pytest.mark.parametrize(
    "change, refusal",
    [
        ("UPDATE meta SET value='17' WHERE key='schema'", "layout 17, not 18"),
        ("DELETE FROM meta WHERE key='schema'", "layout None, not 18"),
        ("CREATE TABLE later (x)", "table later"),
        ("ALTER TABLE client ADD COLUMN later TEXT", "column client.later"),
        ("DROP TABLE ig_account", "no table ig_account"),
    ],
)
def test_a_file_of_another_layout_is_refused_before_anything(
    tmp_path, empty_database, change, refusal
):
    path = build(tmp_path / "pauta.db", change)
    with pytest.raises(importer.Refused, match=refusal):
        importer.import_sqlite(path, empty_database, HOSTS)
    assert nothing_there(empty_database)


def test_a_missing_file_is_refused(tmp_path, empty_database):
    with pytest.raises(importer.Refused, match="no SQLite file"):
        importer.import_sqlite(tmp_path / "nope.db", empty_database, HOSTS)
    assert nothing_there(empty_database)


def test_two_clients_one_name_under_nocase_stop_the_import(tmp_path, empty_database):
    """SQLite's NOCASE told "ÓTICA AÇÃO" from "Ótica Ação"; Postgres's doesn't (decision 14)."""
    path = build(tmp_path / "pauta.db", "INSERT INTO client(id, name) VALUES (9, 'ÓTICA AÇÃO')")
    with pytest.raises(importer.Refused) as e:
        importer.import_sqlite(path, empty_database, HOSTS)
    assert "'Ótica Ação'" in str(e.value) and "'ÓTICA AÇÃO'" in str(e.value)
    assert "Acao" not in str(e.value)  # other letters: another name
    assert nothing_there(empty_database)


def test_a_row_that_differs_after_the_copy_stops_the_import(
    sqlite_file, empty_database, monkeypatch
):
    copy = importer._copy

    def and_change_one(sq, conn, tables):
        copy(sq, conn, tables)
        conn.execute("UPDATE t1.request SET budget = 1500.25 WHERE id = 10")

    monkeypatch.setattr(importer, "_copy", and_change_one)
    with pytest.raises(importer.Mismatch, match="request"):
        importer.import_sqlite(sqlite_file, empty_database, HOSTS)
    assert nothing_there(empty_database)


@pytest.mark.parametrize(
    "change, table",
    [
        ("UPDATE control.membership SET is_admin = 0 WHERE account = 1", "account"),
        ("DELETE FROM t1.event WHERE id = 2", "event"),
        ("UPDATE control.passkey SET public_key = '\\x02' WHERE id = 'aa'", "passkey"),
        ("UPDATE t1.meta SET value = '1.18.0' WHERE key = 'reload'", "meta"),
    ],
)
def test_compare_finds_any_change(sqlite_file, empty_database, change, table):
    importer.import_sqlite(sqlite_file, empty_database, HOSTS)
    sq = sqlite3.connect(f"file:{sqlite_file}?mode=ro", uri=True)
    with system(empty_database) as conn:
        importer.compare(sq, conn)  # what was imported matches
        conn.execute(change)
        with pytest.raises(importer.Mismatch, match=table):
            importer.compare(sq, conn)
    sq.close()


def test_the_command(sqlite_file, empty_database, monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(Database, "from_env", classmethod(lambda cls: empty_database))
    monkeypatch.setenv("PAUTA_STATE_DIR", str(tmp_path / "service"))
    side_files(sqlite_file)
    cli.main(["import-sqlite", str(sqlite_file), "--host", "app.pauta.cc"])
    out = capsys.readouterr().out
    assert f"{sum(COUNTS.values())} rows in {len(COUNTS)} tables" in out
    assert "tenant 1 on app.pauta.cc" in out
    assert f"files in {tmp_path / 'service'}" in out
    assert Paths(tmp_path / "service").meta_secret.read_text() == SIDE["meta-secret"]
    with pytest.raises(SystemExit, match="already has tenant 1"):
        cli.main(["import-sqlite", str(sqlite_file), "--host", "app.pauta.cc"])
    with system(empty_database) as conn:
        with pytest.raises(psycopg.errors.UniqueViolation):  # the copy is committed
            conn.execute("INSERT INTO t1.client(id, name) VALUES (3, 'x')")


@pytest.mark.parametrize(
    "make",
    [
        lambda p: p.write_bytes(b"not a database"),
        lambda p: sqlite3.connect(p).execute("CREATE TABLE x (y)").connection.close(),
    ],
)
def test_a_file_that_is_not_pautas_is_refused(tmp_path, empty_database, make):
    make(tmp_path / "other.db")
    with pytest.raises(importer.Refused, match="not Pauta's SQLite file"):
        importer.import_sqlite(tmp_path / "other.db", empty_database, HOSTS)
    assert nothing_there(empty_database)


SIDE = {  # what release 1.19 keeps beside pauta.db: the environment's...
    "session-key": "s" * 43,
    "push-key": "-----BEGIN PRIVATE KEY-----",
    "meta-secret": "meta app secret",
    "ig-secret": "ig app secret",
    # ...and the team's
    "onedrive-token": '{"refresh_token": "rt"}',
    "meta-token.300000000000003": '{"access_token": "EAA"}',
    "meta-token.legacy": '{"access_token": "EAAold"}',
    "ig-tokens": '{"biz-1": {"token": "IG"}}',
}


def side_files(db: Path) -> None:
    for name, text in SIDE.items():
        Path(f"{db}.{name}").write_text(text)
    Path(f"{db}.onedrive-token.tmp").write_text("half written")  # a write a stop cut short
    for folder, name in (("media", "abc.jpg"), ("thumbs", "7.d1.jpeg")):
        Path(f"{db}.{folder}").mkdir()
        Path(f"{db}.{folder}/{name}").write_bytes(b"\xff\xd8" + name.encode())


def files_in(folder: Path) -> list[str]:
    return sorted(str(p.relative_to(folder)) for p in folder.rglob("*") if p.is_file())


def test_the_files_beside_it_move_to_the_environment_and_tenant_1(
    sqlite_file, empty_database, tmp_path
):
    side_files(sqlite_file)
    before = files_in(tmp_path)
    state = tmp_path / "state"
    importer.import_sqlite(sqlite_file, empty_database, HOSTS, state)

    to = Paths(state)
    for name, text in SIDE.items():
        assert to.of(name).read_text() == text, name
    assert (to.media / "abc.jpg").read_bytes() == b"\xff\xd8abc.jpg"
    assert (to.thumbs / "7.d1.jpeg").read_bytes() == b"\xff\xd87.d1.jpeg"
    assert files_in(state) == sorted(
        [
            *(str(to.of(n).relative_to(state)) for n in SIDE),
            "t1/media/abc.jpg",
            "t1/thumbs/7.d1.jpeg",
        ]
    )  # not the half-written one
    # the old names stay, for a rollback to the SQLite release: the same files, not copies
    assert [f for f in files_in(tmp_path) if not f.startswith("state/")] == before
    assert to.session_key.stat().st_ino == Path(f"{sqlite_file}.session-key").stat().st_ino


def test_a_file_already_in_its_new_place_stops_the_import_before_anything(
    sqlite_file, empty_database, tmp_path
):
    side_files(sqlite_file)
    state = tmp_path / "state"
    Paths(state).onedrive_token.write_text("someone else's")
    with pytest.raises(importer.Refused, match="t1/onedrive-token is there already"):
        importer.import_sqlite(sqlite_file, empty_database, HOSTS, state)
    assert nothing_there(empty_database)
    assert files_in(state) == ["t1/onedrive-token"]


def test_an_import_that_fails_leaves_no_file_behind(
    sqlite_file, empty_database, tmp_path, monkeypatch
):
    side_files(sqlite_file)
    state = tmp_path / "state"
    link = os.link

    def full_disk(src, dst, **kw):
        if "thumbs" in str(dst):
            raise OSError(28, "No space left on device")
        link(src, dst, **kw)

    monkeypatch.setattr(importer.os, "link", full_disk)
    with pytest.raises(OSError, match="No space"):
        importer.import_sqlite(sqlite_file, empty_database, HOSTS, state)
    assert nothing_there(empty_database)
    assert files_in(state) == []
    assert Path(f"{sqlite_file}.thumbs/7.d1.jpeg").exists()  # the old ones untouched


def test_the_files_go_to_the_folder_beside_it_by_default(sqlite_file, empty_database):
    side_files(sqlite_file)
    importer.import_sqlite(sqlite_file, empty_database, HOSTS)
    assert Paths(sqlite_file.parent).meta_secret.read_text() == SIDE["meta-secret"]


def test_commit_refusal_removes_linked_files_and_allows_retry(
    sqlite_file, empty_database, tmp_path, monkeypatch
):
    side_files(sqlite_file)
    state = tmp_path / "state"
    compare = importer.compare

    def refuse_at_commit(sq, conn):
        counts = compare(sq, conn)
        conn.execute(
            "CREATE TABLE control.commit_guard (tenant BIGINT REFERENCES control.tenant(id) "
            "DEFERRABLE INITIALLY DEFERRED)"
        )
        conn.execute("INSERT INTO control.commit_guard VALUES (999)")
        return counts

    monkeypatch.setattr(importer, "compare", refuse_at_commit)
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        importer.import_sqlite(sqlite_file, empty_database, HOSTS, state)
    assert nothing_there(empty_database)
    assert files_in(state) == []
    assert Path(f"{sqlite_file}.session-key").read_text() == SIDE["session-key"]
    monkeypatch.setattr(importer, "compare", compare)
    assert importer.import_sqlite(sqlite_file, empty_database, HOSTS, state) == COUNTS


def test_rows_still_in_the_write_ahead_log_arrive(sqlite_file, empty_database):
    """The 1.19 release runs SQLite in WAL mode: a stop that left `pauta.db-wal` behind must
    not leave its rows behind too."""
    writer = sqlite3.connect(sqlite_file)
    writer.execute("PRAGMA journal_mode = WAL")
    writer.execute("PRAGMA wal_autocheckpoint = 0")
    with writer:
        writer.execute("INSERT INTO event(id, request, kind) VALUES (3, 11, 'created')")
    assert Path(f"{sqlite_file}-wal").stat().st_size > 0
    try:
        counts = importer.import_sqlite(sqlite_file, empty_database, HOSTS)
    finally:
        writer.close()
    assert counts["event"] == COUNTS["event"] + 1
