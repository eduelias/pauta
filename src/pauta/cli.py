"""pauta serve | migrate | import-sqlite | invite | move-link | users | backup | demo | onedrive
| meta | usage

Every command but `migrate` and `import-sqlite` runs as the system scope of one tenant
(--tenant, 1 while there is one). The database is PAUTA_DB (scope.Database.from_env).
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import date, timedelta
from http.server import ThreadingHTTPServer
from pathlib import Path

from psycopg.conninfo import conninfo_to_dict

from . import __version__, importer, obs, schema, sync, usage
from .auth import MOVE_LINK_DAYS, Auth
from .db import Store
from .instagram import Instagram
from .meta import Meta, MetaError
from .onedrive import DriveError, OneDrive
from .paths import Paths
from .publishing import Posts, Publisher
from .scope import Database, Scope, acting


def open_store(tenant: int = 1) -> Store:
    return Store(Database.from_env(), Paths.from_env(tenant))


def cmd_serve(args) -> None:
    from .server import make_handler

    store = open_store(args.tenant)
    auth = Auth(store)
    meta = Meta.from_env(store.paths)
    ig = Instagram.from_env(store.paths)
    handler = make_handler(store, auth, meta=meta, ig=ig)
    httpd = ThreadingHTTPServer((args.host, args.port), handler)
    mode = f"passkeys on {','.join(auth.rp_ids)}" if auth.enabled else "open (no accounts)"
    where = f"database {store.database.environment}, files {store.paths.state}"
    print(f"pauta on http://{args.host}:{args.port} ({mode}), {where}", flush=True)
    obs.setup_logging()
    obs.event("start", version=__version__, auth="passkeys" if auth.enabled else "open")
    if meta.enabled and os.environ.get("PAUTA_META_SYNC") != "off":
        meta.warm()  # the account list, read now: the first page doesn't wait for it
        sync.Scheduler(store, meta).start()
        obs.event("meta_sync_scheduled")
    if ig.enabled and os.environ.get("PAUTA_PUBLISH") != "off":
        Publisher(Posts(store), ig, ig.origin).start()
        obs.event("publisher_started")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass


def cmd_migrate(args) -> None:
    """Bring `control` and every tenant's schema to the newest migration. With --host, also
    make tenant --tenant if it isn't there yet, with its lists, and give it those addresses:
    a laptop's first `make run` (production's tenant 1 comes from the SQLite import)."""
    database = Database.from_env()
    with database.system() as conn:
        schema.migrate(conn, app=database.app_login)
        new = (
            bool(args.host)
            and not conn.execute(
                "SELECT 1 FROM control.tenant WHERE id=%s", (args.tenant,)
            ).fetchone()
        )
        if new:
            schema.add_tenant(conn, args.tenant, app=database.app_login)
        for host in args.host:
            conn.execute(
                "INSERT INTO control.tenant_host(host, tenant) VALUES (%s, %s) "
                "ON CONFLICT (host) DO NOTHING",
                (host.lower(), args.tenant),
            )
    if new:
        with acting(Scope(args.tenant, role="system")):
            Store(database, Paths.from_env(args.tenant)).seed()
    print(
        f"database {database.environment} migrated"
        + (f", tenant {args.tenant} made" if new else "")
    )


def cmd_import_sqlite(args) -> None:
    """Release 1.19's SQLite file into an empty database as tenant 1 (the cut-over). The file
    stays as it is; the files beside it get their places in PAUTA_STATE_DIR (paths.py) as
    second names, the old ones kept for a rollback."""
    database = Database.from_env()
    state = Paths.from_env().state
    try:
        counts = importer.import_sqlite(Path(args.file), database, args.host, state)
    except (importer.Refused, importer.Mismatch) as e:
        sys.exit(f"pauta import-sqlite: {e}; nothing was imported")
    print(
        f"database {database.environment}: {sum(counts.values())} rows in {len(counts)} tables, "
        f"compared and committed, tenant {importer.TENANT} on {', '.join(args.host)}, "
        f"files in {state}"
    )


def cmd_invite(args) -> None:
    auth = Auth(open_store(args.tenant), enabled=True)
    token, expires = auth.create_invite(admin=args.admin, uses=args.uses, days=args.days)
    until = time.strftime("%Y-%m-%d %H:%M", time.localtime(expires))
    who = "admin" if args.admin else "member"
    print(f"{args.base_url.rstrip('/')}/#/entrar/{token}")
    print(f"({who}, {args.uses} use(s), valid until {until})", file=sys.stderr)


def cmd_move_link(args) -> None:
    """A one-time link that gives an existing person a passkey on the home domain (the move
    in decision 4, or a lost phone). Send it to that person only."""
    store = open_store(args.tenant)
    who = str(args.who)
    found = [
        m for m in store.members() if str(m["id"]) == who or m["name"].casefold() == who.casefold()
    ]
    if len(found) != 1:
        sys.exit(f"no single account matches {who!r}; see `pauta users`")
    m = found[0]
    if m["disabled"]:
        sys.exit(f"{m['name']} is disabled; enable them on Configurações → Time first")
    token, expires = Auth(store, enabled=True).create_move(m["id"], args.days * 86400)
    until = time.strftime("%Y-%m-%d %H:%M", time.localtime(expires))
    print(f"{args.base_url.rstrip('/')}/#/mudar/{token}")
    print(f"(for {m['name']}, 1 use, valid until {until})", file=sys.stderr)


def cmd_users(args) -> None:
    store = open_store(args.tenant)
    for m in store.members():
        flags = ("admin " if m["is_admin"] else "") + ("disabled" if m["disabled"] else "")
        where = ",".join(m["domains"]) or "-"
        print(f"{m['id']:>3}  {m['name']:<24} passkeys={m['passkeys']}  on={where}  {flags}")


def cmd_backup(args) -> None:
    """Publish a complete whole-database dump, never a partial file that looks fresh."""
    store = open_store(args.tenant)
    pruned = store.prune_usage(usage.RETENTION_DAYS)
    if pruned:
        print(f"pruned {pruned} usage row(s) older than {usage.RETENTION_DAYS} days")
    directory = Path(args.dir)
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, tmpname = tempfile.mkstemp(prefix=".pauta-", suffix=".tmp", dir=directory)
    os.close(fd)
    tmp = Path(tmpname)
    dest = directory / f"pauta-{time.strftime('%Y%m%d-%H%M%S')}-{tmp.stem[7:]}.dump"
    params = conninfo_to_dict(store.database._system.conninfo)
    env = dict(os.environ)
    for key, name in (
        ("host", "PGHOST"),
        ("port", "PGPORT"),
        ("dbname", "PGDATABASE"),
        ("user", "PGUSER"),
        ("password", "PGPASSWORD"),
        ("passfile", "PGPASSFILE"),
    ):
        if key in params:
            env[name] = params[key]
    try:
        subprocess.run(["pg_dump", "--format=custom", "--file", str(tmp)], check=True, env=env)
        tmp.replace(dest)
        if args.copy_to:
            other = Path(args.copy_to)
            other.mkdir(parents=True, exist_ok=True, mode=0o700)
            fd, copyname = tempfile.mkstemp(prefix=".pauta-", suffix=".tmp", dir=other)
            os.close(fd)
            copy = Path(copyname)
            try:
                shutil.copyfile(dest, copy)
                copy.replace(other / dest.name)
            finally:
                copy.unlink(missing_ok=True)
        cutoff = time.time() - args.keep_days * 86400
        for folder in (directory, Path(args.copy_to)) if args.copy_to else (directory,):
            for old in folder.glob("pauta-*.dump"):
                if old.name != dest.name and old.stat().st_mtime < cutoff:
                    old.unlink()
    finally:
        tmp.unlink(missing_ok=True)
    print(dest)


def cmd_demo(args) -> None:
    """Fill an empty database with made-up clients and requests, to see the app working."""
    store = open_store(args.tenant)
    if store.clients() and not args.force:
        sys.exit("the database already has clients; --force to add demo data anyway")
    today = date.today()
    d = lambda n: (today + timedelta(days=n)).isoformat()  # noqa: E731
    clients = [
        ("Clínica Bem Estar", "Estética", "Ana", "(11) 98888-0000", "@clinicabemestar", "Liberado"),
        (
            "Padaria Trigo de Ouro",
            "Alimentação",
            "Seu Jorge",
            "(11) 97777-1212",
            "@trigodeouro",
            "Liberado",
        ),
        ("Studio Lume Pilates", "Saúde", "Carla", "(21) 99654-3321", "@studiolume", "Solicitado"),
        ("Ótica Visão Clara", "Varejo", "Marcos", "(31) 98123-4567", "@visaoclara", "Liberado"),
        (
            "Colégio Horizonte",
            "Educação",
            "Patrícia",
            "(41) 99111-2233",
            "@colegiohorizonte",
            "Pendente",
        ),
    ]
    ids = {}
    for name, seg, contact, wa, ig, access in clients:
        c = store.save_client(
            {
                "name": name,
                "segment": seg,
                "contact": contact,
                "whatsapp": wa,
                "instagram": ig,
                "ad_account": str(1000000000 + len(ids) * 7919),
                "access": access,
                "drive_url": "https://drive.google.com/",
                "since": d(-90 + len(ids) * 11),
                "state": "Ativo",
            }
        )
        ids[name] = c["id"]
    reqs = [
        (
            "Clínica Bem Estar",
            "Criar campanha",
            "Limpeza de pele com 20% de desconto em novembro",
            "Mensagens no WhatsApp",
            "Mulheres de 25 a 50 anos, interesse em estética",
            "Raio de 8 km da clínica",
            1500,
            "Tem saldo",
            d(1),
            "Alta",
            "doing",
        ),
        (
            "Padaria Trigo de Ouro",
            "Novos criativos",
            "Trocar os criativos do panetone: 3 posts e 2 stories com a foto nova da vitrine",
            "Visitas ao perfil",
            "Bairro e arredores",
            "Raio de 3 km",
            400,
            "Saldo baixo",
            d(-2),
            "Média",
            "todo",
        ),
        (
            "Studio Lume Pilates",
            "Criar campanha",
            "Aula experimental grátis para novos alunos",
            "Cadastros (formulário)",
            "Mulheres 30+, interesse em pilates e bem-estar",
            "Zona Sul do Rio",
            900,
            "Tem saldo",
            d(4),
            "Alta",
            "waiting",
        ),
        (
            "Ótica Visão Clara",
            "Ajustar verba",
            "Subir a verba da campanha de lentes para R$ 60/dia",
            "Vendas no site",
            "",
            "",
            1800,
            "Tem saldo",
            d(0),
            "Média",
            "todo",
        ),
        (
            "Colégio Horizonte",
            "Relatório",
            "Relatório de matrículas de outubro",
            "",
            "",
            "",
            None,
            "",
            d(6),
            "Baixa",
            "todo",
        ),
        (
            "Clínica Bem Estar",
            "Pausar campanha",
            "Pausar a campanha de botox até dezembro",
            "",
            "",
            "",
            None,
            "",
            d(-5),
            "Média",
            "done",
        ),
    ]
    for client, kind, what, goal, aud, region, budget, bal, due, prio, status in reqs:
        r = store.create_request(
            {
                "client": ids[client],
                "kind": kind,
                "what": what,
                "goal": goal,
                "audience": aud,
                "region": region,
                "budget": budget,
                "balance": bal,
                "due": due,
                "priority": prio,
                "creatives_url": "https://drive.google.com/",
            },
            None,
        )
        if status != "todo":
            extra = {"status": status}
            if status == "waiting":
                extra["missing"] = "Falta a liberação da conta de anúncios pelo cliente."
            store.update_request(r["id"], extra, None)
    store.comment(1, "Criativos aprovados pela Ana, subindo hoje à tarde.", None)
    # the ledger (decision 7): one client in each state of the Financeiro panel
    pays = {
        "Clínica Bem Estar": [-75, -45, -14],  # paid, the fourth month starts in ~16 days
        "Padaria Trigo de Ouro": [-66, -36],  # third month started 6 days ago: late
        "Studio Lume Pilates": [-25],  # the second month starts in 5 days: due soon
        "Ótica Visão Clara": [],  # awaiting the first payment
    }
    for name, days in pays.items():
        for n in days:
            store.add_payment(ids[name], {"paid_on": d(n), "amount": 100, "method": "Pix"}, None)
    store.save_client({"state": "Pausado"}, ids["Colégio Horizonte"])
    print(f"demo data in database {store.database.environment}")


def cmd_onedrive(args) -> None:
    """status (account, folder, space), connect (the code flow, in the terminal) or
    disconnect. Uses the same token file as the service (paths.py)."""
    drive = OneDrive.from_env(open_store(args.tenant).paths)
    if not drive.enabled:
        sys.exit("PAUTA_ONEDRIVE_CLIENT_ID is not set; see deploy/README.md")
    try:
        if args.action == "disconnect":
            drive.disconnect()
            print("disconnected; the files stay in OneDrive")
            return
        if args.action == "connect":
            p = drive.start_connect()
            print(f"Open {p['verification_uri']} and enter the code {p['user_code']}", flush=True)
            while (state := drive.poll()) == "pending":
                time.sleep(args.poll)
            if state != "connected":
                sys.exit(f"not connected: {state}")
        st = drive.status(quota=True)
    except DriveError as e:
        sys.exit(f"onedrive: {e}")
    if not st["connected"]:
        sys.exit("not connected (pauta onedrive connect, or Configurações → Arquivos)")
    print(f"connected as {st['name']} <{st['account']}>")
    print(f"folder {st['folder']}, files up to {st['max_mb']} MB, token renewed {st['refreshed']}")
    q = st.get("quota") or {}
    if q.get("total"):
        print(f"space {q['used'] / 2**30:.1f} of {q['total'] / 2**30:.0f} GB used")
    elif st.get("used") is not None:
        print(f"pauta's folder holds {st['used'] / 2**20:.1f} MB")
    if st["error"]:
        sys.exit(f"problem: {st['error']}")


def cmd_usage(args) -> None:
    """The usage report (decision 11) over the last --days; --enable/--disable switch the
    log for this team's file (a team may ask for that)."""
    store = open_store(args.tenant)
    if args.enable or args.disable:
        store.set_usage_enabled(bool(args.enable))
        state = "enabled" if args.enable else "disabled"
        print(f"usage log {state} in database {store.database.environment}")
        return
    print(usage.render(usage.summary(store, days=args.days)))


def cmd_reload(args) -> None:
    """Make every open tab reload itself: at its next change of screen, never in the middle
    of a form. The running server notices within a couple of seconds. Tabs loaded before
    1.15 don't know the mark; they see the "A Pauta foi atualizada" bar after a release."""
    store = open_store(args.tenant)
    mark = store.force_reload()
    where = f"database {store.database.environment}"
    print(f"reload mark {mark} in {where}: open tabs reload at their next screen")


def cmd_meta(args) -> None:
    """sync: one pass of the campaign sync over every connected portfolio (the hourly one by
    default, --days for more); status: the connections, the linked accounts, the last sync."""
    store = open_store(args.tenant)
    meta = Meta.from_env(store.paths)
    if not meta.enabled:
        sys.exit("PAUTA_META_APP_ID/PAUTA_META_CONFIG_ID or the secret file are missing")
    meta.on_change = store.sync_connections
    store.sync_connections(meta.connections())
    if args.action == "sync":
        try:
            out = sync.run(store, meta, days=args.days)
        except MetaError as e:
            sys.exit(f"meta: {e}")
        print(
            f"{out['connections']} portfolio(s), {out['accounts']} account(s), "
            f"{out['campaigns_new']} new campaign(s), {out['insight_rows']} day row(s), "
            f"{out['linked']} request(s) linked"
        )
        for err in out["errors"]:
            print(f"account {err['account']}: {err['error']}", file=sys.stderr)
        if out["errors"]:
            sys.exit(1)
        return
    conns = store.connections()
    if not conns:
        sys.exit("not connected (Configurações → Meta → Conectar Meta)")
    accounts = store.meta_accounts()
    problems = []
    for c in conns:
        n = sum(1 for a in accounts if a["business_id"] == c["business_id"])
        who = f" by {c['by_name']}" if c["by_name"] else ""
        print(
            f"portfolio {c['business_name'] or c['business_id']} ({c['business_id']}): "
            f"{c['state']}, connected {c['connected_at']}{who}, {n} account(s), "
            f"last sync {c['last_sync'] or 'never'}"
        )
        if c["error"]:
            problems.append(c["error"])
    linked = sum(1 for a in accounts if a["client"])
    print(f"{len(accounts)} ad account(s), {linked} linked to a client")
    last = store.sync_state()
    print(f"last sync {last['last_sync'] or 'never'}")
    if last["sync_error"]:
        problems.append(last["sync_error"])
    if problems:
        sys.exit(f"problem: {problems[0]}")


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="pauta")
    p.add_argument("--version", action="version", version=f"pauta {__version__}")
    p.add_argument("--tenant", type=int, default=1, help="the team (1 while there is one)")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve", help="run the web app")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8088)
    s.set_defaults(fn=cmd_serve)
    s = sub.add_parser("migrate", help="bring the database to this release's layout")
    s.add_argument("--host", action="append", default=[], help="make the tenant, on this address")
    s.set_defaults(fn=cmd_migrate)
    s = sub.add_parser("import-sqlite", help="the SQLite file of 1.19 into an empty database")
    s.add_argument("file", help="the pauta.db the running release has just closed")
    s.add_argument("--host", action="append", required=True, help="tenant 1's address")
    s.set_defaults(fn=cmd_import_sqlite)
    s = sub.add_parser("invite", help="make an invite link (the first one makes the admin)")
    s.add_argument("--admin", action="store_true")
    s.add_argument("--uses", type=int, default=1)
    s.add_argument("--days", type=float, default=7)
    s.add_argument("--base-url", default="https://app.pauta.cc")
    s.set_defaults(fn=cmd_invite)
    s = sub.add_parser("move-link", help="a one-time passkey link for an existing account")
    s.add_argument("who", help="account id or name (see `pauta users`)")
    s.add_argument("--days", type=float, default=MOVE_LINK_DAYS)
    s.add_argument("--base-url", default="https://app.pauta.cc")
    s.set_defaults(fn=cmd_move_link)
    s = sub.add_parser("users", help="list accounts")
    s.set_defaults(fn=cmd_users)
    s = sub.add_parser("backup", help="an atomic whole-database pg_dump into a directory")
    s.add_argument("--dir", default="backups")
    s.add_argument("--keep-days", type=int, default=30)
    s.add_argument("--copy-to")
    s.set_defaults(fn=cmd_backup)
    s = sub.add_parser("demo", help="fill an empty database with made-up data")
    s.add_argument("--force", action="store_true")
    s.set_defaults(fn=cmd_demo)
    s = sub.add_parser("onedrive", help="the OneDrive that holds request files")
    s.add_argument("action", choices=["status", "connect", "disconnect"])
    s.add_argument("--poll", type=float, default=5, help=argparse.SUPPRESS)
    s.set_defaults(fn=cmd_onedrive)
    s = sub.add_parser("usage", help="how the team uses the app (decision 11)")
    s.add_argument("--days", type=int, default=7, help="days back, today included")
    g = s.add_mutually_exclusive_group()
    g.add_argument("--enable", action="store_true", help="switch the usage log on")
    g.add_argument("--disable", action="store_true", help="switch the usage log off")
    s.set_defaults(fn=cmd_usage)
    s = sub.add_parser("reload", help="make every open tab reload itself")
    s.set_defaults(fn=cmd_reload)
    s = sub.add_parser("meta", help="the Meta connection and the campaign sync")
    s.add_argument("action", choices=["sync", "status"])
    s.add_argument("--days", type=int, default=sync.HOURLY_DAYS, help="days back to sync")
    s.set_defaults(fn=cmd_meta)
    args = p.parse_args(argv)
    if args.fn in (cmd_migrate, cmd_import_sqlite):
        return args.fn(args)
    with acting(Scope(args.tenant, role="system")):
        args.fn(args)


if __name__ == "__main__":
    main()
