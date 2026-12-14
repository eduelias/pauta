"""Clients."""

from __future__ import annotations

from urllib.parse import parse_qs, urlparse

from ..db import Invalid
from ..meta import MetaError
from . import ID, META_DOWN, _stale, finance_visible, staff_only


def install(route, store, auth, drive, meta):
    # ---- clients ----------------------------------------------------------------------

    @route("GET", f"/api/clients/{ID}/sellers")
    def client_sellers(self, viewer, _body, cid):
        staff_only(viewer)
        return store.client_sellers(int(cid))

    @route("PUT", f"/api/clients/{ID}/sellers")
    def assign_sellers(self, viewer, body, cid):
        staff_only(viewer)
        return store.set_client_sellers(int(cid), body, viewer["account"])

    @route("GET", f"/api/clients/{ID}/meta-accounts")
    def meta_choices(self, viewer, _body, cid):
        staff_only(viewer)
        cid = int(cid)
        store.client(cid)
        rows = store.meta_accounts()
        return {
            "linked": [r for r in rows if r["client"] and r["client"]["id"] == cid],
            "available": [r for r in rows if not r["client"]],
        }

    @route("PUT", f"/api/clients/{ID}/meta-accounts/([0-9]{{3,20}})")
    def link_meta(self, viewer, body, cid, aid):
        staff_only(viewer)
        cid = int(cid)
        store.client(cid)
        if type(body.get("linked")) is not bool:
            raise Invalid("informe se a conta deve ser vinculada")
        if body["linked"] and body.get("confirm_history") is not True:
            raise Invalid("confirme o vínculo de todo o histórico de campanhas")
        row = store.link_meta_account(
            aid, cid if body["linked"] else None, viewer["account"], for_client=cid
        )
        store.meta_log(
            "linked" if body["linked"] else "unlinked",
            row["business_id"],
            viewer["account"],
            account_id=row["id"],
            account_name=row["name"],
            client_name=(row["client"] or {}).get("name"),
        )
        return row

    @route("GET", "/api/clients")
    def list_clients(self, viewer, _body):
        return store.clients()

    @route("POST", "/api/clients")
    def new_client(self, viewer, body):
        body.pop("billed", None)
        return _client_for(self, viewer, store.save_client(body, by=viewer["account"]))

    @route("GET", f"/api/clients/{ID}")
    def get_client(self, viewer, _body, cid):
        return _client_for(self, viewer, store.client(int(cid)))

    @route("PATCH", f"/api/clients/{ID}")
    def edit_client(self, viewer, body, cid):
        body.pop("billed", None)  # that one goes through /billing, with the finance check
        return _client_for(self, viewer, store.save_client(body, int(cid), viewer["account"]))

    def _client_for(self, viewer, client: dict) -> dict:
        if not finance_visible(viewer, store.finance_settings()):
            client = {**client, "billing": None, "payments": []}
        return client

    @route("GET", f"/api/clients/{ID}/meta")
    def client_meta(self, viewer, _body, cid):
        """This client's linked ad accounts with this month's numbers (from the Meta
        cache; a cold cache reads Meta). Meta off or not connected is not an error, and
        neither is Meta failing: 200 with `error` (the reason for admins, a neutral line
        for members) so the card says so instead of the page breaking."""
        store.client(int(cid))  # 404 for an unknown client
        if not meta.connected:
            return {"connected": False, "accounts": []}
        try:
            live = {a["id"]: a for a in meta.accounts()}  # a cold cache syncs the rows
        except MetaError as e:
            if not store.client(int(cid))["meta_accounts"]:
                return {"connected": True, "accounts": []}  # nothing to show anyway
            error = str(e) if viewer["is_admin"] else META_DOWN
            return {"connected": True, "accounts": [], "error": error}
        linked = store.client(int(cid))["meta_accounts"]
        rows = {r["id"]: r for r in store.meta_accounts()}
        names = {c["business_id"]: c["business_name"] for c in meta.connections()}
        return {
            "connected": True,
            "accounts": [
                {**live[a["id"]], "stale": False}
                if a["id"] in live
                else {**_stale(rows[a["id"]], names), "stale": True}
                for a in linked
            ],
        }

    @route("DELETE", f"/api/clients/{ID}", "admin")
    def delete_client(self, viewer, _body, cid):
        query = parse_qs(urlparse(self.path).query)
        with_requests = query.get("with_requests") == ["1"]
        n = store.delete_client(int(cid), with_requests=with_requests)
        return {"ok": True, "requests_deleted": n}
