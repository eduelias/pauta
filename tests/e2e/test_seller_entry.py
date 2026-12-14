"""Synthetic seller invite/passkey journey. The rollout gate stays closed in real builds."""

import re

import pytest
from playwright.sync_api import expect
from test_journeys import join

import pg
from pauta import auth as auth_module

pytestmark = pytest.mark.e2e


def test_seller_joins_files_a_request_and_signs_back_in(live, device, monkeypatch):
    base, auth, store = live
    pg.member("Team admin", is_admin=1)
    monkeypatch.setattr(auth_module, "SELLERS_ENABLED", True)
    token, _ = auth.create_invite(role="seller")
    seller = device()
    # Usage has no seller grant yet; the UI restriction belongs to the next slice.
    seller.expected.add((403, "/api/usage"))
    page = seller.page
    join(page, base, token, "Seller A")
    assert len(seller.passkeys()) == 1
    expect(page.locator('#nav a[href="#/financeiro"]')).to_have_count(0)
    page.get_by_role("link", name="Novo pedido").first.click()
    page.click("#newclient")
    page.fill("#qc input[name=name]", "Seller client")
    page.get_by_role("button", name="Criar cliente").click()
    expect(page.locator("select[name=client] option:checked")).to_have_text("Seller client")
    page.fill("textarea[name=what]", "A seller briefing")
    page.get_by_role("button", name="Enviar pedido").click()
    expect(page).to_have_url(re.compile(r"#/pedido/\d+$"))
    expect(page.locator("textarea.req-title")).to_have_value("A seller briefing")
    cid = store.clients()[0]["id"]
    store.save_client({"state": "Encerrado"}, cid)
    page.goto(f"{base}/#/cliente/{cid}")
    expect(page.locator("#cname")).to_contain_text("Inativo")
    expect(page.locator("#lifecycle")).to_have_count(0)
    expect(page.locator('[data-seg="state"]')).to_have_count(0)
    expect(page.locator(".client-hero a")).to_have_count(0)
    expect(page.locator("#app")).to_contain_text("A seller briefing")
    store.save_client({"state": "Ativo"}, cid)
    page.goto(f"{base}/#/pedido/{store.requests()[0]['id']}")
    # Logout invalidates the session; the same passkey signs the seller back in.
    assert page.request.post(f"{base}/api/logout", data={}).status == 200
    page.reload()
    expect(page.locator("#login")).to_be_visible()
    page.click("#login")
    expect(page.locator("#mechip")).to_contain_text("Seller A")
    expect(page.locator("textarea.req-title")).to_have_value("A seller briefing")
