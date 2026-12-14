"""Campanhas' Visão geral (docs/campaign-overview-spec.md): every client on one row, the
ones that need a look first. `rows` and `flags` are pure arithmetic over what
`Store.campaign_overview` sums from the stored daily numbers; `build` gathers their inputs
(Meta's kept account list for the balances, never a fresh read when one is kept), and
`open_by_alerts` turns the flags the team chose into pedidos after a sync.

A row's flags are fixed rules a person can check against Ads Manager. They always compare
the last 7 full days with the 7 before (never today: its numbers are still moving, and
conversions keep arriving for days), and each has a floor so a client spending a few reais
a day doesn't cry wolf.
"""

from __future__ import annotations

from datetime import date, timedelta

from . import obs, scope
from .db import CAMPAIGN_DEFAULTS, CAMPAIGN_STATES, InactiveClient, cents_per, period_results
from .meta import NOT_CONNECTED, MetaError, local_today

FLAG_DAYS = 7  # the flags' two windows: the last 7 full days and the 7 before
TREND_DAYS = 14  # the small line on each row, ending yesterday
# the thresholds are the team's (Configurações → Campanhas): what each means is next to
# db.CAMPAIGN_DEFAULTS, the values a team that never opened the panel gets
DEFAULTS = CAMPAIGN_DEFAULTS

ACT, WATCH, NOTE = 2, 1, 0  # a flag's level: the row sorts by its highest

NO_DATA = "sem dados novos da Meta"


def previous(since: str, until: str) -> tuple[str, str]:
    """The period of the same length right before `since`..`until`."""
    a, b = date.fromisoformat(since), date.fromisoformat(until)
    n = (b - a).days + 1
    return (a - timedelta(days=n)).isoformat(), (a - timedelta(days=1)).isoformat()


def flag_windows(today: str) -> tuple[tuple[str, str], tuple[str, str]]:
    """(the last FLAG_DAYS full days, the FLAG_DAYS before them), both ending before today."""
    end = date.fromisoformat(today) - timedelta(days=1)
    start = end - timedelta(days=FLAG_DAYS - 1)
    return (start.isoformat(), end.isoformat()), previous(start.isoformat(), end.isoformat())


def trend_window(today: str) -> tuple[str, str]:
    end = date.fromisoformat(today) - timedelta(days=1)
    return (end - timedelta(days=TREND_DAYS - 1)).isoformat(), end.isoformat()


def sums(rows: list) -> dict:
    """A window's totals over daily rows (of one client's campaigns). Results add up only
    when every row that names what it counts names the same thing, the rule the client's
    total follows on the list; `mixed` says they didn't."""
    spend = sum(r["spend_cents"] for r in rows)
    clicks = sum(r["link_clicks"] for r in rows)
    kinds = {r["result_indicator"] for r in rows if r["result_indicator"]}
    counted = [r["results"] for r in rows if r["results"] is not None]
    same = len(kinds) == 1 and bool(counted)
    return {
        "spend_cents": spend,
        "link_clicks": clicks,
        "impressions": sum(r["impressions"] for r in rows),
        "cpl_cents": cents_per(spend, clicks),
        "result_indicator": next(iter(kinds)) if same else "",
        "mixed": len(kinds) > 1,
        **period_results(sum(counted) if same else None, spend),
    }


def pct(now, before) -> int | None:
    """The change from `before` to `now` in whole percent; None when there is no "before"
    to compare with, or no "now"."""
    if now is None or not before:
        return None
    return round((now - before) * 100 / before)


def compare(now: dict, before: dict, min_count: int = 1) -> dict:
    """How cost and volume moved between two windows' `sums`. By result when the earlier
    window counted at least `min_count` of one thing and the newer one counts nothing
    else: no results now is zero of it, the fall that matters most (a broken link, form
    or pixel). Otherwise by link click, the one figure that compares across objectives."""
    by_result = bool(
        (before["results"] or 0) >= min_count
        and not now["mixed"]
        and now["result_indicator"] in ("", before["result_indicator"])
    )
    if by_result:
        cost = pct(now["cost_per_result_cents"], before["cost_per_result_cents"])
        volume = pct(now["results"] or 0, before["results"])
    else:
        enough = before["link_clicks"] >= min_count
        cost = pct(now["cpl_cents"], before["cpl_cents"]) if enough else None
        volume = pct(now["link_clicks"], before["link_clicks"]) if enough else None
    return {
        "kind": "result" if by_result else "click",
        "cost_pct": cost,
        "volume_pct": volume,
        "spend_pct": pct(now["spend_cents"], before["spend_cents"]),
    }


NO_CHANGE = {"kind": "click", "cost_pct": None, "volume_pct": None, "spend_pct": None}


def whole(c: dict, since: str) -> bool:
    """Whether the client had numbers from `since` on: a window that starts before its
    first day isn't a whole one, and comparing with it makes a new campaign look like a
    tenfold rise."""
    return bool(c["first_day"]) and c["first_day"] <= since


def days_left(remaining_cents: int | None, last: dict) -> int | None:
    """How many days what is left on the account covers at the last FLAG_DAYS' pace; None
    when Meta gives no balance or nothing was spent."""
    if remaining_cents is None or last["spend_cents"] <= 0:
        return None
    return int(remaining_cents * FLAG_DAYS // last["spend_cents"])


def balance(accounts: list[dict]) -> dict | None:
    """A client's balance from its ad accounts, each {remaining_cents, spend_cents: its own
    spend in the last FLAG_DAYS, active: a campaign is live on it}: what is left on the
    account that runs out first and in how many days ({remaining_cents, days_left}). A
    balance belongs to one account, so each is divided by its own spend. Only an account
    with something live counts: one at zero is out today whatever it spent, one Meta gives
    no balance for, or that spent nothing, has no day count and hides no other. When none
    has one: what is left on the live ones (on all, when nothing is live), and no days.
    None when Meta gives no balance."""
    live = [a for a in accounts if a["active"]]  # elsewhere nothing is running out
    known = [a["remaining_cents"] for a in live or accounts if a["remaining_cents"] is not None]
    timed = []
    for a in live:
        days = 0 if a["remaining_cents"] == 0 else days_left(a["remaining_cents"], a)
        if days is not None:
            timed.append((days, a["remaining_cents"]))
    if timed:
        days, left = min(timed)
        return {"remaining_cents": left, "days_left": days}
    return {"remaining_cents": sum(known), "days_left": None} if known else None


def _plural(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def flags(
    c: dict,
    today: str,
    left: dict | None = None,
    problem: str = "",
    reviews_used: bool = True,
    rules: dict = DEFAULTS,
) -> list[dict]:
    """What a row has to say for itself, most urgent first: [{key, level, text}]. `c` is a
    `Store.campaign_overview` row; `left` is the client's `balance` (None when Meta gives
    none); `problem` is why Meta's numbers aren't arriving for this client ("" when they
    are); `reviews_used` is whether the team marks Visto hoje at all (a team that never
    did isn't told so on every row); `rules` are the team's thresholds
    (`Store.campaign_settings`)."""
    out: list[dict] = []
    last, before = c["sums"]["last"], c["sums"]["before"]
    remaining_cents = left["remaining_cents"] if left else None
    # nothing left at all is its own case: it is said whatever the pace was (an account
    # empty for a week spent nothing in the last 7 days), and never as "acaba hoje"
    empty = bool(remaining_cents == 0 and c["active"] and rules["low_balance_days"])
    stopped = ""
    if c["quiet"]:
        stopped = "sem entrega desde ontem"
        if c["quiet"] < c["active"]:
            stopped = f"{c['quiet']} de {c['active']} campanhas sem entrega desde ontem"
    if problem:
        out.append({"key": "no_data", "level": ACT, "text": problem})
    elif stopped and not empty:
        # without numbers arriving, "no delivery" would only repeat `problem`
        out.append({"key": "stopped", "level": ACT, "text": stopped})
    days = left["days_left"] if left and c["active"] else None
    if empty:
        # no balance and no delivery are one event, the first the cause: one alert says both
        text = f"saldo acabou: {stopped}" if stopped and not problem else "saldo acabou"
        out.append({"key": "balance", "level": ACT, "text": text})
    elif days is not None and days < rules["low_balance_days"]:
        text = f"saldo para {_plural(days, 'dia', 'dias')}" if days else "saldo acaba hoje"
        out.append({"key": "balance", "level": ACT, "text": text})
    since = flag_windows(today)[1][0]  # where the earlier window starts
    floor = rules["min_spend"] * 100
    if whole(c, since) and min(last["spend_cents"], before["spend_cents"]) >= floor:
        ch = compare(last, before, rules["min_count"])
        what = "resultados" if ch["kind"] == "result" else "cliques"
        unit = "resultado" if ch["kind"] == "result" else "clique"
        steady = ch["spend_pct"] is not None and abs(ch["spend_pct"]) <= rules["same_spend_pct"]
        if steady and ch["volume_pct"] is not None and ch["volume_pct"] <= -rules["drop_pct"]:
            # at the same spend this is the cost rising too: one sentence says both
            text = f"{what} caíram {-ch['volume_pct']}% com o mesmo investimento"
            out.append({"key": "volume", "level": WATCH, "text": text})
        elif ch["kind"] == "result" and not last["results"]:
            # nothing back: there is no cost per result left to compare
            more = " com mais investimento" if (ch["spend_pct"] or 0) > 0 else ""
            out.append({"key": "volume", "level": WATCH, "text": f"resultados caíram a zero{more}"})
        elif ch["cost_pct"] is not None and ch["cost_pct"] >= rules["rise_pct"]:
            text = f"custo por {unit} subiu {ch['cost_pct']}% em {FLAG_DAYS} dias"
            out.append({"key": "cost", "level": WATCH, "text": text})
    if c["active"] and reviews_used and rules["unseen_days"]:
        seen = c["last_seen"]
        ago = (date.fromisoformat(today) - date.fromisoformat(seen)).days if seen else None
        if ago is None:
            out.append({"key": "unseen", "level": NOTE, "text": "ainda sem análise"})
        elif ago >= rules["unseen_days"]:
            text = f"sem análise há {_plural(ago, 'dia', 'dias')}"
            out.append({"key": "unseen", "level": NOTE, "text": text})
    return sorted(out, key=lambda f: -f["level"])


def rows(
    clients: list[dict],
    today: str,
    previous_since: str,
    balances: dict[int, dict | None],
    problems: dict[int, str],
    seen: dict[int, dict],
    reviews_used: bool,
    rules: dict = DEFAULTS,
) -> list[dict]:
    """The screen's rows from `Store.campaign_overview`'s: each with the period's sums, how
    it moved against the period before (which starts on `previous_since`; `partial` and no
    percentages when the client's numbers start after that), the trend's days, the balance
    (`balances`: each client's `balance`) and its flags, the ones that need a look first
    (highest flag, then how many, then spend)."""
    out = []
    for c in clients:
        left = balances.get(c["id"])
        marks = flags(c, today, left, problems.get(c["id"], ""), reviews_used, rules)
        full = whole(c, previous_since)
        change = compare(c["sums"]["period"], c["sums"]["previous"]) if full else NO_CHANGE
        out.append(
            {
                "id": c["id"],
                "name": c["name"],
                "segment": c["segment"],
                "contact": c["contact"],
                "whatsapp": c["whatsapp"],
                "currency": c["currency"],
                "campaigns": c["campaigns"],
                "active": c["active"],
                "period": c["sums"]["period"],
                "change": {**change, "partial": not full},
                "days": c["days"],
                "balance": left,
                "seen_today": seen.get(c["id"]),
                "last_seen": c["last_seen"],
                "flags": marks,
                "level": max((f["level"] for f in marks), default=-1),
            }
        )
    out.sort(key=lambda r: (-r["level"], -len(r["flags"]), -r["period"]["spend_cents"]))
    return out


def team_day(store) -> str:
    """The team's today: the first linked ad account's day (its time zone), else the
    default zone's. Never the server's own date (du7 runs on CET, Brazil is behind)."""
    tz = next((a["timezone_name"] for a in store.meta_accounts() if a["client"]), "")
    return local_today(tz).isoformat()


def build(store, meta, since: str, until: str, today: str, admin: bool = True) -> list[dict]:
    """The Visão geral's rows for `since`..`until`: the stored sums, each client's balance
    from Meta's kept account list (none when Meta won't say) and why its numbers aren't
    arriving (the reason spelled out for an `admin`, a neutral line for anyone else)."""
    last, before = flag_windows(today)
    windows = {
        "period": (since, until),
        "previous": previous(since, until),
        "last": last,
        "before": before,
    }
    clients = store.campaign_overview(windows, trend_window(today), today)
    for c in clients:
        c["sums"] = {name: sums(days) for name, days in c.pop("rows").items()}
    live: dict[str, dict] = {}
    if meta.connected:
        try:
            live = {a["id"]: a for a in meta.accounts()}
        except MetaError:
            pass  # a balance is never the list's problem: shown as null
    revoked = {  # a connection out of use: every account under it
        c["business_id"]: c["error"] or c["state"]
        for c in (meta.connections() if scope.current().role == "seller" else store.connections())
        if c["state"] != "ok"
    }
    # per ad account, in the flags' last window: what it spent ("Não acompanhar"
    # campaigns draw on the same balance) and whether a campaign is live on it
    spent: dict[str, int] = {}
    running: set[str] = set()
    for c in store.campaign_rows(*last, CAMPAIGN_STATES):
        for k in c["campaigns"]:
            spent[k["account_id"]] = spent.get(k["account_id"], 0) + k["spend_cents"]
            if k["state"] == "active":
                running.add(k["account_id"])
    accounts: dict[int, list[dict]] = {}
    problems: dict[int, str] = {}
    for a in store.meta_accounts():
        if not a["client"]:
            continue
        cid = a["client"]["id"]
        left = ((live.get(a["id"]) or {}).get("balance") or {}).get("remaining_cents")
        accounts.setdefault(cid, []).append(
            {
                "remaining_cents": left,
                "spend_cents": spent.get(a["id"], 0),
                "active": a["id"] in running,
            }
        )
        # else the account's own trouble in the last pass, never its neighbours' (kept
        # in memory: empty from a restart until the first pass ends, a minute later)
        why = revoked.get(a["business_id"]) or meta.unsynced.get(a["id"])
        if not meta.connected:
            why = NOT_CONNECTED
        if why:
            problems[cid] = f"{NO_DATA}: {why}" if admin else NO_DATA
    return rows(
        clients,
        today,
        windows["previous"][0],
        {cid: balance(mine) for cid, mine in accounts.items()},
        problems,
        store.seen_on(today),
        store.reviews_used(),
        store.campaign_settings(),
    )


def opening(rows: list[dict], open_on: dict[str, str], recent: set) -> list[tuple]:
    """The pedidos the team's rules open after a sync: (client id, kind, what), one per
    kind a row's flags are mapped to in `open_on` (two flags on one kind make one pedido
    with both sentences), none for a (client, kind) in `recent` (`Store.recent_kinds`)."""
    out = []
    for r in rows:
        texts: dict[str, list[str]] = {}
        for f in r["flags"]:
            kind = open_on.get(f["key"])
            if kind and (r["id"], kind) not in recent:
                texts.setdefault(kind, []).append(f["text"])
        out += [(r["id"], kind, "; ".join(t)) for kind, t in texts.items()]
    return out


def open_by_alerts(store, meta) -> int:
    """After a sync: one pedido per alert the team mapped to a kind (Configurações →
    Campanhas), unless that client has one of that kind open or opened in the last
    FLAG_DAYS days (the alerts look back that far, so a fix takes that long to show).
    Returns how many were opened."""
    open_on = store.campaign_settings()["open_on"]
    if not open_on:
        return 0
    today = team_day(store)
    last = flag_windows(today)[0]
    since = (date.fromisoformat(today) - timedelta(days=FLAG_DAYS)).isoformat()
    todo = opening(build(store, meta, *last, today), open_on, store.recent_kinds(since))
    opened = 0
    for cid, kind, what in todo:
        try:
            store.create_request({"client": cid, "kind": kind, "what": what}, None, alert=True)
        except InactiveClient:
            continue  # Inactivation can also race with a sync already in progress.
        opened += 1
    if opened:
        obs.event("alert_requests", opened=opened)
    return opened
