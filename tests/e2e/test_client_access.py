"""Staff explicitly grants seller history and links ad accounts from the client page."""

import pytest
from playwright.sync_api import expect

import pg

pytestmark = pytest.mark.e2e


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_staff_confirms_seller_history_and_meta_linking(live, device, theme):
    base, auth, store = live
    staff = pg.member("Staff")
    seller = pg.member("Seller A")
    with pg.control() as db:
        db.execute("UPDATE membership SET role='seller' WHERE account=?", (seller,))
    client = store.save_client({"name": "Alpha"})
    store.sync_meta_accounts([{"id": "123", "name": "Alpha Ads"}])
    d = device(color_scheme=theme, viewport={"width": 390, "height": 844})
    value = auth.make_cookie(staff, secure=False).split(";", 1)[0].split("=", 1)[1]
    d.context.add_cookies([{"name": "pauta_session", "value": value, "url": base}])
    page = d.page
    page.goto(f"{base}/#/cliente/{client['id']}")
    expect(page.get_by_role("heading", name="Acesso de parceiros")).to_be_visible()
    page.get_by_label("Seller A", exact=True).check()
    page.get_by_role("button", name="Salvar acesso").click()
    expect(page.get_by_role("dialog")).to_contain_text("todo o histórico")
    page.get_by_role("button", name="Cancelar", exact=True).click()
    page.reload()
    expect(page.get_by_label("Seller A", exact=True)).not_to_be_checked()
    page.get_by_label("Seller A", exact=True).check()
    page.get_by_role("button", name="Salvar acesso").click()
    page.get_by_role("button", name="Confirmar acesso", exact=True).click()
    expect(page.locator(".toast")).to_contain_text("Acesso salvo")
    page.reload()
    expect(page.get_by_label("Seller A", exact=True)).to_be_checked()
    page.get_by_label("Conta disponível").select_option("123")
    page.get_by_role("button", name="Vincular conta", exact=True).click()
    expect(page.get_by_role("dialog")).to_contain_text("histórico de campanhas")
    page.get_by_role("button", name="Confirmar vínculo", exact=True).click()
    expect(page.locator("#clientlinks")).to_contain_text("Alpha Ads")
    expect(page.get_by_role("button", name="Desvincular Alpha Ads")).to_be_visible()
    page.reload()
    expect(page.get_by_role("button", name="Desvincular Alpha Ads")).to_be_visible()
    page.get_by_role("button", name="Desvincular Alpha Ads").click()
    expect(page.get_by_role("dialog")).to_contain_text("revogados")
    page.get_by_role("button", name="Confirmar desvínculo").click()
    expect(page.get_by_role("button", name="Desvincular Alpha Ads")).to_have_count(0)
    page.get_by_label("Seller A", exact=True).uncheck()
    page.get_by_role("button", name="Salvar acesso").click()
    expect(page.get_by_role("dialog")).to_contain_text("revogados")
    page.get_by_role("button", name="Confirmar acesso").click()
    expect(page.locator(".toast")).to_contain_text("Acesso salvo")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
