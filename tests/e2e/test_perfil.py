"""Perfil in a real browser (decision 10): the person's own name, WhatsApp and e-mail, their
passkeys (a label each, one more from this device, one removed while another stays, a link
for a new phone) and the way out of every device."""

import re

import pytest
from playwright.sync_api import expect

import pg

pytestmark = pytest.mark.e2e


def join(device, base, auth, name, admin=False, **context_args):
    d = device(**context_args)
    token, _ = auth.create_invite(admin=admin)
    d.page.goto(f"{base}/#/entrar/{token}")
    d.page.fill("#join input[name=name]", name)
    d.page.get_by_role("button", name="Criar passkey e entrar").click()
    expect(d.page.locator(".hello h1")).to_be_visible()
    return d


def rows(page):
    return page.locator("#passkeys .member")


def test_name_whatsapp_and_email_are_the_persons(live, device):
    base, auth, store = live
    join(device, base, auth, "Piero Sales")
    nato = join(device, base, auth, "Renato Lima", admin=True)
    page = nato.page

    # from the account menu
    page.click("#mechip")
    page.locator(".menu").get_by_role("link", name="Meu perfil").click()
    expect(page.get_by_role("heading", name="Perfil", exact=True)).to_be_visible()
    expect(page.locator("#me")).to_contain_text("Renato Lima")
    expect(page.locator("#me .tag", has_text="Admin")).to_be_visible()

    # the team's rule for names still applies, with its message
    nato.expected.add((400, "/api/me"))
    page.fill("#myname", "piero sales")
    page.click("#saveme")
    expect(page.locator(".toast")).to_contain_text("já tem alguém da equipe com esse nome")
    expect(page.locator("#mechip")).to_contain_text("Renato Lima")

    page.fill("#myname", "Nato Lima")
    page.fill("#mywa", " +55 11 90000-0000 ")
    page.fill("#myemail", "nato@example.com")
    page.click("#saveme")
    expect(page.locator(".toast")).to_have_text("Salvo")
    expect(page.locator("#mechip")).to_contain_text("Nato Lima")
    page.reload()
    expect(page.locator("#myname")).to_have_value("Nato Lima")
    expect(page.locator("#mywa")).to_have_value("+55 11 90000-0000")
    expect(page.locator("#myemail")).to_have_value("nato@example.com")
    expect(page.locator("#me .avatar img")).to_have_attribute(
        "src", re.compile(r"^https://gravatar\.com/avatar/")
    )
    with pg.control() as conn:
        row = conn.execute("SELECT name, whatsapp FROM account WHERE id=2").fetchone()
    assert tuple(row) == ("Nato Lima", "+55 11 90000-0000")

    expect(page.locator("#me")).to_contain_text("Só você vê o número")
    # the team's page shows the person, never the number, not even to this admin
    page.goto(f"{base}/#/configuracoes")
    expect(page.locator(".member", has_text="Nato Lima")).to_be_visible()
    expect(page.locator("#app")).not_to_contain_text("90000-0000")


def test_passkeys_add_one_here_rename_and_remove_the_other(live, device):
    base, auth, store = live
    laptop = join(device, base, auth, "Renato Lima", admin=True)
    page = laptop.page
    page.goto(f"{base}/#/perfil")
    expect(rows(page)).to_have_count(1)
    expect(page.locator("#passkeys .panel-head")).to_contain_text("1 aparelho")
    first = rows(page).first
    assert first.locator(".who b").inner_text().strip()  # a label from the browser
    expect(first).to_contain_text("nunca usada")
    expect(first.get_by_role("button", name="Remover")).to_be_disabled()  # the only one

    # a second passkey from this device. The browser refuses a duplicate on one
    # authenticator (excludeCredentials), so the device forgets the first one first, as a
    # reinstalled OS would; the account keeps both until the person removes one.
    laptop.cdp.send("WebAuthn.clearCredentials", {"authenticatorId": laptop.authenticator})
    page.get_by_role("button", name="Adicionar passkey neste aparelho").click()
    expect(page.locator(".toast")).to_have_text("Passkey adicionada neste aparelho")
    expect(rows(page)).to_have_count(2)
    expect(page.locator("#passkeys .panel-head")).to_contain_text("2 aparelhos")
    expect(rows(page).first.get_by_role("button", name="Remover")).to_be_enabled()

    page.once("dialog", lambda d: d.accept("iPhone antigo"))
    rows(page).first.get_by_role("button", name="Renomear").click()
    expect(rows(page).first.locator(".who b")).to_have_text("iPhone antigo")
    assert [k["label"] for k in auth.passkeys(1)][0] == "iPhone antigo"

    page.once("dialog", lambda d: d.accept())
    rows(page).first.get_by_role("button", name="Remover").click()
    expect(page.locator(".toast")).to_have_text("Passkey removida")
    expect(rows(page)).to_have_count(1)
    expect(rows(page).first).not_to_contain_text("iPhone antigo")
    expect(rows(page).first.get_by_role("button", name="Remover")).to_be_disabled()
    assert store.members()[0]["passkeys"] == 1

    # out everywhere, then back in with the passkey that stayed on this device
    page.click("#logout")
    expect(page.locator("#login")).to_be_visible()
    page.click("#login")
    expect(page.locator("#mechip")).to_contain_text("Renato Lima")
    page.goto(f"{base}/#/perfil")
    expect(rows(page).first).to_contain_text("usada agora")


def test_a_link_for_my_new_phone(live, device):
    base, auth, _ = live
    join(device, base, auth, "Edu Saleh", admin=True)  # the first account is the admin
    laptop = join(device, base, auth, "Piero Sales")
    page = laptop.page
    page.goto(f"{base}/#/perfil")
    page.get_by_role("button", name="Link de nova passkey").click()
    box = page.locator("#mv-me .qrbox")
    expect(box).to_contain_text("Seu link de nova passkey")
    expect(box).to_contain_text("Só para você")
    expect(box).to_contain_text("Vale uma vez, por 10 minutos")  # not an admin's 3 days
    expect(page.locator("#passkeys")).to_contain_text("por 10 minutos")
    url = box.locator("code.invlink").inner_text()
    assert url.startswith(f"{base}/#/mudar/")
    expect(box.get_by_role("button", name="Copiar link")).to_be_visible()
    wa = box.get_by_role("link", name="Enviar no WhatsApp").get_attribute("href")
    assert wa.startswith("https://wa.me/?text=") and "Meu%20link" in wa and "Oi%2C" not in wa

    phone = device(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
    phone.page.goto(url)
    expect(phone.page.get_by_role("heading", name="Olá, Piero!")).to_be_visible()
    phone.page.get_by_role("button", name="Criar passkey neste aparelho").click()
    expect(phone.page.locator(".hello h1")).to_contain_text("Piero")
    # the phone's own Perfil, reached from the avatar in the top bar
    phone.page.click("#topnew")
    expect(phone.page.get_by_role("heading", name="Perfil", exact=True)).to_be_visible()
    expect(rows(phone.page)).to_have_count(2)
    expect(phone.page.locator("#me .tag", has_text="Admin")).to_have_count(0)  # a member

    page.reload()
    expect(rows(page)).to_have_count(2)
    other = device()
    other.expected.add((404, "/api/move/"))
    other.page.goto(url)  # spent
    expect(other.page.get_by_role("heading", name="Link expirado")).to_be_visible()

    # the phone is lost after all: removing its passkey from the laptop signs the phone out
    # at once, while the laptop carries on (a fresh cookie came with the answer)
    page.once("dialog", lambda d: d.accept())
    rows(page).nth(1).get_by_role("button", name="Remover").click()
    expect(page.locator(".toast")).to_have_text("Passkey removida")
    expect(rows(page)).to_have_count(1)
    phone.page.reload()
    expect(phone.page.locator("#login")).to_be_visible()
    expect(phone.page.locator("#mechip")).to_be_hidden()
    page.goto(f"{base}/#/configuracoes")
    expect(page.locator("#mechip")).to_contain_text("Piero")
    expect(page.locator(".member", has_text="Piero Sales")).to_be_visible()


def fresh(page, url):
    """Open `url` as a new page load (from the same page, a new hash is only a hashchange)."""
    page.goto("about:blank")
    page.goto(url)


def test_the_app_opens_on_the_screen_the_person_chose(live, device):
    base, auth, store = live
    laptop = join(device, base, auth, "Piero Sales", admin=True)
    page = laptop.page
    painel, quadro = page.locator(".hello h1"), page.get_by_role("heading", name="Quadro")

    # as always: the Painel, and Perfil says so; Campanhas isn't offered with Meta off
    page.goto(f"{base}/#/perfil")
    expect(page.locator("#mystart")).to_have_value("")
    offered = page.locator("#mystart option").all_inner_texts()
    assert offered[:4] == ["Painel", "Quadro", "Pedidos", "Clientes"]
    assert "Campanhas" not in offered
    page.select_option("#mystart", "quadro")
    page.click("#saveme")
    expect(page.locator(".toast")).to_have_text("Salvo")
    expect(page.locator("#mystart")).to_have_value("quadro")
    with pg.control() as conn:
        assert conn.execute("SELECT start FROM account WHERE id=1").fetchone()[0] == "quadro"

    # opened by the bare address (the icon, the typed domain): the Quadro, marked in the menu
    for bare in (base, f"{base}/", f"{base}/#/"):
        fresh(page, bare)
        expect(quadro).to_be_visible()
        assert page.url == f"{base}/#/quadro"
    expect(page.locator('#nav [data-nav="#/quadro"]')).to_have_class(re.compile(r"\bon\b"))

    # the Painel stays one click away in the menu, and a reload of it is still the Painel
    page.locator("#nav a", has_text="Painel").click()
    expect(painel).to_be_visible()
    assert page.url == f"{base}/#/painel"
    expect(page.locator("#nav a", has_text="Painel")).to_have_class(re.compile(r"\bon\b"))
    page.reload()
    expect(painel).to_be_visible()
    page.goto(f"{base}/#/pedidos")
    expect(page.get_by_role("heading", name="Pedidos")).to_be_visible()
    # the logo is home, and home is now the Quadro: no stop at the Painel on the way back
    page.locator(".side .brand").click()
    expect(quadro).to_be_visible()
    assert page.url == f"{base}/#/quadro"
    # "Cancelar" on a new request goes to "#/", inside the app: the Painel, not the Quadro
    page.goto(f"{base}/#/novo")
    page.get_by_role("link", name="Cancelar").click()
    expect(painel).to_be_visible()

    # an address of its own still opens what it names
    fresh(page, f"{base}/#/clientes")
    expect(page.get_by_role("heading", name="Clientes")).to_be_visible()

    # it is the person's, not the device's: the phone opens on the Quadro too
    value = auth.make_cookie(1, secure=False).split(";")[0].split("=", 1)[1]
    phone = device(viewport={"width": 390, "height": 844}, is_mobile=True)
    phone.context.add_cookies([{"name": "pauta_session", "value": value, "url": base}])
    phone.page.goto(base)
    expect(phone.page.get_by_role("heading", name="Quadro")).to_be_visible()
    expect(phone.page.locator("#tabbar a", has_text="Painel")).to_have_attribute("href", "#/painel")
    # the tab bar has no Quadro when Campanhas or Financeiro takes its slot: the logo leads back
    phone.page.locator("#tabbar a", has_text="Pedidos").click()
    expect(phone.page.get_by_role("heading", name="Pedidos")).to_be_visible()
    phone.page.locator(".topbar .brand").click()
    expect(phone.page.get_by_role("heading", name="Quadro")).to_be_visible()

    # out and in again with the passkey lands there as well
    page.goto(f"{base}/#/perfil")
    page.click("#logout")
    expect(page.locator("#login")).to_be_visible()
    page.click("#login")
    expect(quadro).to_be_visible()


def test_an_open_tab_offers_a_reload_after_a_release(live, device, monkeypatch):
    base, auth, _ = live
    page = join(device, base, auth, "Piero Sales", admin=True).page
    bar = page.locator("#updatebar")
    page.goto(f"{base}/#/quadro")
    expect(page.get_by_role("heading", name="Quadro")).to_be_visible()
    expect(bar).to_have_count(0)
    shown = page.locator(".brand .ver").first.inner_text()

    # a release goes out while the tab stays open: the next thing the person does shows the
    # bar, and it stays from screen to screen (one bar, not one per answer)
    for module in ("pauta.server", "pauta.routes.account"):  # the answers' header, the boot data
        monkeypatch.setattr(f"{module}.__version__", "99.0.0")
    page.locator("#nav a", has_text="Pedidos").click()
    expect(page.get_by_role("heading", name="Pedidos")).to_be_visible()
    expect(bar).to_contain_text("A Pauta foi atualizada")
    page.locator("#nav a", has_text="Clientes").click()
    expect(page.get_by_role("heading", name="Clientes")).to_be_visible()
    expect(bar).to_have_count(1)
    assert page.locator(".brand .ver").first.inner_text() == shown  # still the old page

    # the reload is the person's to press: the same screen, on the new version, no bar
    bar.get_by_role("button", name="Recarregar").click()
    expect(page.locator(".brand .ver").first).to_have_text("v99.0.0")
    expect(page.get_by_role("heading", name="Clientes")).to_be_visible()
    page.locator("#nav a", has_text="Pedidos").click()
    expect(page.get_by_role("heading", name="Pedidos")).to_be_visible()
    expect(bar).to_have_count(0)


def mark_load(page):
    """Mark this page load: the mark is on <html>, so it is gone once the page reloads."""
    page.evaluate("document.documentElement.dataset.sameLoad = '1'")


def test_the_server_can_make_an_open_tab_reload(live, device):
    """`pauta reload` (or a release that raises RELOAD_EPOCH): the tab reloads by itself, but
    at a change of screen, never under a form that is being filled."""
    base, auth, store = live
    page = join(device, base, auth, "Piero Sales", admin=True).page
    page.goto(f"{base}/#/perfil")
    expect(page.locator("#myname")).to_have_value("Piero Sales")
    mark_load(page)

    # the mark changes while the person is on a form: saving it talks to the server, and the
    # page stays (what they typed in the other field too)
    store.force_reload()
    page.fill("#mywa", "+55 11 90000-0000")
    page.fill("#myemail", "piero@example.com")
    page.fill("#myname", "Piero S")
    page.click("#saveme")
    expect(page.locator(".toast")).to_have_text("Salvo")
    expect(page.locator("html")).to_have_attribute("data-same-load", "1")

    # the next change of screen is the reload: straight to the screen they asked for
    page.locator("#nav a", has_text="Clientes").click()
    expect(page.get_by_role("heading", name="Clientes")).to_be_visible()
    expect(page.locator("html")).not_to_have_attribute("data-same-load", "1")
    assert page.url == f"{base}/#/clientes"
    expect(page.locator("#updatebar")).to_have_count(0)
    expect(page.locator("#mechip")).to_contain_text("Piero S")  # the save went through

    # on a fresh page the mark is the one it loaded with: no reload for nothing
    mark_load(page)
    page.locator("#nav a", has_text="Pedidos").click()
    expect(page.get_by_role("heading", name="Pedidos")).to_be_visible()
    expect(page.locator("html")).to_have_attribute("data-same-load", "1")

    # a second order within the minute doesn't spin the page: the bar asks instead
    store.force_reload()
    page.locator("#nav a", has_text="Clientes").click()
    expect(page.get_by_role("heading", name="Clientes")).to_be_visible()
    expect(page.locator("#updatebar")).to_contain_text("A Pauta foi atualizada")
    expect(page.locator("html")).to_have_attribute("data-same-load", "1")
    page.locator("#updatebar").get_by_role("button", name="Recarregar").click()
    expect(page.locator("html")).not_to_have_attribute("data-same-load", "1")
    expect(page.get_by_role("heading", name="Clientes")).to_be_visible()
    expect(page.locator("#updatebar")).to_have_count(0)


def test_a_reload_order_met_while_a_screen_loads_reloads_right_there(live, device):
    base, auth, store = live
    page = join(device, base, auth, "Piero Sales", admin=True).page
    page.goto(f"{base}/#/quadro")
    expect(page.get_by_role("heading", name="Quadro")).to_be_visible()
    mark_load(page)
    store.force_reload()  # the tab sat idle meanwhile: it learns of it from the screen's own data
    page.locator("#nav a", has_text="Pedidos").click()
    expect(page.locator("html")).not_to_have_attribute("data-same-load", "1")
    expect(page.get_by_role("heading", name="Pedidos")).to_be_visible()
    assert page.url.startswith(f"{base}/#/pedidos")
    expect(page.locator("#updatebar")).to_have_count(0)


def test_a_start_screen_out_of_sight_falls_back_to_the_painel(live, device):
    base, auth, store = live
    page = join(device, base, auth, "Renato Lima", admin=True).page
    auth.set_start(1, "campanhas")  # chosen while Meta was on; it is off here
    fresh(page, base)
    expect(page.locator(".hello h1")).to_be_visible()
    assert page.url in (base, f"{base}/")
    expect(page.locator("#nav a", has_text="Painel")).to_have_attribute("href", "#/")
    # Perfil keeps showing the choice, so saving something else doesn't drop it
    page.goto(f"{base}/#/perfil")
    expect(page.locator("#mystart")).to_have_value("campanhas")
    page.fill("#mywa", "31600000000")
    page.click("#saveme")
    expect(page.locator(".toast")).to_have_text("Salvo")
    with pg.control() as conn:
        row = conn.execute("SELECT start, whatsapp FROM account WHERE id=1").fetchone()
    assert tuple(row) == ("campanhas", "31600000000")


def test_phone_can_reach_configuracoes_from_perfil(live, device):
    base, auth, _store = live
    phone = device(viewport={"width": 390, "height": 844})
    page = join(lambda: phone, base, auth, "Renato Lima", admin=True).page
    page.goto(f"{base}/#/perfil")
    expect(page.get_by_role("heading", name="Perfil")).to_be_visible()
    page.get_by_role("link", name="Configurações").click()
    expect(page.get_by_role("heading", name="Configurações")).to_be_visible()
