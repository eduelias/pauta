"use strict";
// Pauta: the clients list and one client.
// Shares app.js's globals; index.html loads it after app.js.

// ---------- clients -------------------------------------------------------------------------
const CLIENT_STATE_LABEL = { Ativo: "Ativo", Pausado: "Pausado", Encerrado: "Inativo" };
const clientStateLabel = (state) => CLIENT_STATE_LABEL[state] || state;

// What the clients can be ordered by, in the order of the list's columns: the label, the
// direction it starts in (the one people want first: A to Z, the most requests in the open,
// the latest request), the value, and how each direction reads on the button that turns it.
const CLIENT_SORTS = {
  name: ["Nome", 1, (c) => c.name, ["A → Z", "Z → A"]],
  segment: ["Segmento", 1, (c) => c.segment || "", ["A → Z", "Z → A"]],
  state: ["Situação", 1, (c) => BOOT.options.state.indexOf(c.state), ["Ativos primeiro", "Inativos primeiro"]],
  open: ["Em aberto", -1, (c) => c.open_requests, ["Menos primeiro", "Mais primeiro"]],
  total: ["Pedidos", -1, (c) => c.total_requests, ["Menos primeiro", "Mais primeiro"]],
  last: ["Último pedido", -1, (c) => c.last_request || "", ["Mais antigo primeiro", "Mais recente primeiro"]],
  since: ["Cliente desde", 1, (c) => c.since || "", ["Mais antigo primeiro", "Mais novo primeiro"]],
};
// "Ótica" next to "Oficina", "Cliente 2" before "Cliente 10"
const ptCompare = (a, b) => a.localeCompare(b, "pt-BR", { sensitivity: "base", numeric: true });

// A closed client stays at the end whatever the order (unless the order is the state itself),
// one with nothing to order by (no segment, no request yet) comes after the ones that have
// it, in either direction, and the name settles a tie.
function sortClients(list, key, dir) {
  const value = CLIENT_SORTS[key][2];
  return [...list].sort((a, b) => {
    const closed = key === "state" ? 0 : (a.state === "Encerrado") - (b.state === "Encerrado");
    if (closed) return closed;
    const x = value(a), y = value(b);
    if (x !== y && (x === "" || y === "")) return x === "" ? 1 : -1;
    const d = typeof x === "number" ? x - y : ptCompare(x, y);
    return d * dir || ptCompare(a.name, b.name);
  });
}

// Cards or a list, and the order: each person's own choice, kept in this browser.
function clientPrefs() {
  let saved;
  try { saved = JSON.parse(localStorage.getItem("pauta.clients") || "{}") || {}; } catch { saved = {}; }
  const sort = Object.hasOwn(CLIENT_SORTS, saved.sort) ? saved.sort : "name";
  return { view: saved.view === "list" ? "list" : "cards", sort, dir: [1, -1].includes(saved.dir) ? saved.dir : CLIENT_SORTS[sort][1] };
}

const NOWA = () => `<span class="nowa" title="Sem WhatsApp cadastrado: o relatório não abre a conversa">${icon("wa")}sem WhatsApp</span>`;

function clientCards(list) {
  return `<div class="cgrid">${list.map((c) => `<a class="ccard ${c.state === "Encerrado" ? "closed" : ""}" href="#/cliente/${c.id}">
      <div class="top">${avatar(c.name, "md")}<div style="min-width:0"><b>${esc(c.name)}</b><span>${esc(c.segment || "Sem segmento")}${c.instagram ? ` · ${esc(c.instagram)}` : ""}</span></div></div>
      <div class="foot"><span class="state ${esc(c.state)}">${esc(clientStateLabel(c.state))}</span>${c.whatsapp ? "" : NOWA()}
        ${c.open_requests ? `<span class="open">${c.open_requests} em aberto</span>` : `<span>${c.total_requests} pedido${c.total_requests === 1 ? "" : "s"}</span>`}
        ${c.last_request ? `<span style="margin-left:auto">${esc(ago(c.last_request))}</span>` : ""}</div></a>`).join("")}</div>`;
}

// The list: a line per client, a column per thing to order by; a heading orders by its
// column, and again turns the order round. The name takes the width the others leave and is
// cut short before the list is wider than the screen; a narrow screen drops the two columns
// that say least. On the phone the headings are gone ("Ordenar por" above does it) and a
// line keeps the name, the state, the segment, what is open and the last request.
function clientTable(list, pref) {
  const none = '<span class="faint">—</span>';
  const cell = {
    name: (c) => `<div class="who"><a class="cl" href="#/cliente/${c.id}">${avatar(c.name)}<b>${esc(c.name)}</b></a>${c.whatsapp ? "" : NOWA()}</div>`,
    segment: (c) => esc(c.segment) || none,
    state: (c) => `<span class="state ${esc(c.state)}">${esc(clientStateLabel(c.state))}</span>`,
    open: (c) => c.open_requests ? `<b>${c.open_requests}</b><span class="unit"> em aberto</span>` : '<span class="faint">0</span>',
    total: (c) => c.total_requests || '<span class="faint">0</span>',
    last: (c) => c.last_request ? esc(ago(c.last_request)) : none,
    since: (c) => c.since ? esc(fmtDate(c.since, { month: "short", year: "numeric" })) : none,
  };
  const head = ([k, [label]]) => {
    const on = k === pref.sort;
    return `<th class="c-${k}" aria-sort="${on ? (pref.dir > 0 ? "ascending" : "descending") : "none"}"><button type="button" data-sort="${k}">${label}${on ? icon(pref.dir > 0 ? "up" : "down") : ""}</button></th>`;
  };
  return `<table class="table ctable"><thead><tr>${Object.entries(CLIENT_SORTS).map(head).join("")}</tr></thead><tbody>
    ${list.map((c) => `<tr data-id="${c.id}" class="${c.state === "Encerrado" ? "closed" : ""}${c.open_requests ? "" : " idle"}">${Object.keys(CLIENT_SORTS).map((k) => `<td class="c-${k}">${cell[k](c)}</td>`).join("")}</tr>`).join("")}
    </tbody></table>`;
}

async function viewClients(query) {
  const clients = await api("GET", "/api/clients");
  let q = query.get("q") || "";
  const states = BOOT.options.state;
  let st = states.includes(query.get("s")) ? query.get("s") : "";
  const pref = clientPrefs();
  const count = (s) => clients.filter((c) => !s || c.state === s).length;
  app.innerHTML = `<div>
    <div class="head"><div><h1>Clientes</h1><p>${clients.filter((c) => c.state === "Ativo").length} ativos de ${clients.length}.</p></div>
      <div class="actions"><a class="btn primary" href="#/cliente/novo">${icon("plus")}Novo cliente</a></div></div>
    <div class="toolbar"><div class="search">${icon("search")}<input class="input" id="q" placeholder="Buscar cliente…" value="${esc(q)}"></div>
      <div class="seg" id="states">${["", ...states].map((s) => `<button type="button" data-v="${esc(s)}" class="${s === st ? "on" : ""}">${esc(s === "Encerrado" ? "Inativos" : s || "Todos")} <span class="n">${count(s)}</span></button>`).join("")}</div>
      <div class="ctools"><label class="pick">Ordenar por<select class="input" id="sort">${Object.entries(CLIENT_SORTS).map(([k, [label]]) => `<option value="${k}">${label}</option>`).join("")}</select></label>
        <button type="button" class="btn" id="dir" title="Inverter a ordem"></button>
        <div class="seg views" id="view" role="group" aria-label="Como mostrar os clientes">${[["cards", "grid", "Cartões"], ["list", "list", "Lista"]].map(([v, i, t]) => `<button type="button" data-v="${v}" aria-label="${t}" title="${t}">${icon(i)}</button>`).join("")}</div></div></div>
    <div id="grid"></div></div>`;
  const draw = () => {
    const n = q.trim().toLowerCase();
    const list = sortClients(clients.filter((c) => (!st || c.state === st) && (!n || [c.name, c.segment, c.contact, c.instagram].join(" ").toLowerCase().includes(n))), pref.sort, pref.dir);
    $("#sort").value = pref.sort;
    $("#dir").textContent = CLIENT_SORTS[pref.sort][3][pref.dir > 0 ? 0 : 1];
    $$("#view button").forEach((b) => { b.classList.toggle("on", b.dataset.v === pref.view); b.setAttribute("aria-pressed", b.dataset.v === pref.view); });
    $("#grid").innerHTML = list.length ? (pref.view === "list" ? clientTable(list, pref) : clientCards(list))
      : `<div class="panel empty"><span class="big">🏢</span>${clients.length ? (st && !n ? `Nenhum cliente ${esc(clientStateLabel(st).toLowerCase())}.` : "Nenhum cliente encontrado.") : "Nenhum cliente ainda. Comece cadastrando o primeiro."}</div>`;
  };
  const choose = (change, what) => {
    change();
    try { localStorage.setItem("pauta.clients", JSON.stringify(pref)); } catch { /* private mode: not remembered */ }
    track("filter", { what });
    draw();
  };
  // a column starts in its own direction; asking for the same one again turns it round
  const order = (key) => choose(() => { pref.dir = key === pref.sort ? -pref.dir : CLIENT_SORTS[key][1]; pref.sort = key; }, "sort");
  $("#q").addEventListener("input", (e) => { q = e.target.value; draw(); });
  $("#states").addEventListener("click", (e) => {
    const b = e.target.closest("button");
    if (!b) return;
    st = b.dataset.v;
    $$("#states button").forEach((x) => x.classList.toggle("on", x === b));
    keepHash(st ? `#/clientes?s=${encodeURIComponent(st)}` : "#/clientes");
    draw();
  });
  $("#sort").addEventListener("change", (e) => choose(() => { pref.sort = e.target.value; pref.dir = CLIENT_SORTS[pref.sort][1]; }, "sort"));
  $("#dir").addEventListener("click", () => order(pref.sort));
  $("#view").addEventListener("click", (e) => {
    const b = e.target.closest("button");
    if (b && b.dataset.v !== pref.view) choose(() => { pref.view = b.dataset.v; }, "view");
  });
  $("#grid").addEventListener("click", (e) => {
    const th = e.target.closest("[data-sort]");
    if (th) return order(th.dataset.sort);
    const tr = e.target.closest("tr[data-id]");  // the whole line opens the client, as the card does
    if (tr && !e.target.closest("a")) location.hash = `#/cliente/${tr.dataset.id}`;
  });
  draw();
}

function clientForm(c = {}) {
  const o = BOOT.options;
  return `<div class="form-grid">
    <div class="field wide"><label>Nome</label><input class="input" name="name" data-f="name" required value="${esc(c.name || "")}" placeholder="Ex.: Clínica Bem Estar"></div>
    <div class="field wide wa"><label>${icon("wa")}WhatsApp do cliente</label><input class="input" name="whatsapp" data-f="whatsapp" inputmode="tel" value="${esc(c.whatsapp || "")}" placeholder="(DDD) 9XXXX-XXXX"><span class="hint">para abrir a conversa do relatório daqui</span></div>
    <div class="field"><label>Segmento</label><select class="input" name="segment" data-f="segment">${selectOpts(o.segment, c.segment || "")}</select></div>
    <div class="field"><label>Cliente desde</label><input class="input" type="date" name="since" data-f="since" value="${esc(c.since || "")}"></div>
    <div class="field"><label>Contato no cliente</label><input class="input" name="contact" data-f="contact" value="${esc(c.contact || "")}" placeholder="Nome de quem fala com a gente"></div>
    <div class="field"><label>Instagram / página</label><input class="input" name="instagram" data-f="instagram" value="${esc(c.instagram || "")}" placeholder="@perfil"></div>
    <div class="field"><label>ID da conta de anúncios</label><input class="input" name="ad_account" data-f="ad_account" value="${esc(c.ad_account || "")}" placeholder="1234567890"><span class="hint">Referência informada; não vincula a conta da Meta.</span></div>
    <div class="field wide"><label>Link da página de anúncios</label><input class="input" name="ads_page" data-f="ads_page" value="${esc(c.ads_page || "")}" placeholder="https://www.facebook.com/ads/library/…"></div>
    <div class="field"><label>Acesso à conta</label>${seg("access", o.access, c.access || "Pendente")}</div>
    <div class="field"><label>Situação</label>${ME.is_seller ? esc(clientStateLabel(c.state || "Ativo")) : seg("state", o.state, c.state || "Ativo", CLIENT_STATE_LABEL)}</div>
    <div class="field wide"><label>Pasta de criativos (Drive)</label><input class="input" name="drive_url" data-f="drive_url" value="${esc(c.drive_url || "")}" placeholder="https://drive.google.com/…"></div>
    <div class="field wide"><label>Observações</label><textarea class="input" name="notes" data-f="notes">${esc(c.notes || "")}</textarea></div>
  </div>`;
}

async function viewNewClient() {
  app.innerHTML = `<div style="max-width:860px">
    <div class="head"><div><h1>Novo cliente</h1><p>Os dados fixos, preenchidos uma vez.</p></div></div>
    <form class="panel" id="f" autocomplete="off">${clientForm()}
      <div class="spread mt-lg"><a class="btn ghost" href="#/clientes">Cancelar</a><button class="btn primary big">${icon("check")}Salvar cliente</button></div></form></div>`;
  const f = $("#f");
  const segs = { access: "Pendente", state: "Ativo" };
  $$("[data-seg]", f).forEach((s) => s.addEventListener("click", (e) => {
    const b = e.target.closest("button");
    if (!b) return;
    $$("button", s).forEach((x) => x.classList.toggle("on", x === b));
    segs[s.dataset.seg] = b.dataset.v;
  }));
  f.addEventListener("submit", async (e) => {
    e.preventDefault();
    const btn = $("button.primary", f);
    btn.disabled = true;
    try {
      const c = await api("POST", "/api/clients", { ...Object.fromEntries(new FormData(f)), ...segs });
      track("client_saved", { new: true });
      toast("Cliente salvo");
      location.hash = `#/cliente/${c.id}`;
    } catch (err) { toast(err.message, true); btn.disabled = false; }
  });
}

async function viewClient(_q, id, previousRoot = null) {
  let c = await api("GET", `/api/clients/${id}`);
  if (previousRoot && !previousRoot.isConnected) return;
  const open = c.state === "Encerrado" ? [] : c.requests.filter(isOpen).sort(sortOpen);
  const past = c.requests.filter((r) => c.state === "Encerrado" || !isOpen(r));
  app.innerHTML = `<div>
    <div class="crumb"><a href="#/clientes">Clientes</a><span>/</span><span>${esc(c.name)}</span></div>
    ${c.state === "Encerrado" ? `<p class="muted">Cliente inativo: pedidos e campanhas abaixo são históricos. Os status originais foram preservados.</p><a class="btn small" href="#/campanhas?client=${c.id}">Histórico de campanhas</a>` : ""}
    <div class="client-hero">${avatar(c.name, "lg")}<div style="flex:1;min-width:200px"><h1 id="cname">${esc(c.name)} <span class="state ${esc(c.state)}">${esc(clientStateLabel(c.state))}</span></h1>
      <p class="muted" style="margin:4px 0 0">${esc(c.segment || "Sem segmento")}${c.since ? ` · cliente desde ${esc(fmtDate(c.since, { month: "long", year: "numeric" }))}` : ""}</p></div>
      ${c.state !== "Encerrado" ? `<a class="btn primary" href="#/novo/${c.id}">${icon("plus")}Novo pedido</a>` : ""}</div>
    <div class="req">
      <div>
        <section class="panel"><div class="panel-head"><h2>Em aberto</h2><span class="muted small">${open.length}</span></div>
          ${open.length ? `<div class="rcards">${open.map((r) => rcard(r, { client: false })).join("")}</div>` : `<div class="empty">Nenhum pedido em aberto.</div>`}</section>
        <section class="panel"><div class="panel-head"><h2>Resumo do período</h2></div><div id="cresumo"></div></section>
        ${past.length ? `<section class="panel"><div class="panel-head"><h2>Histórico</h2><span class="muted small">${past.length}</span></div>
          <div class="rcards">${past.map((r) => rcard(r, { client: false })).join("")}</div></section>` : ""}
        <section class="panel"><div class="panel-head"><h2>Cadastro</h2><span class="muted small">Salva sozinho</span></div>
          <div class="quiet-off">${clientForm(c)}</div></section>
      </div>
      <aside><div class="panel clientbox"><div class="panel-head"><h3>Atalhos</h3></div>${clientRows(c)}</div>
        <div id="clientmeta"></div>
        ${ME.is_seller ? "" : '<section class="panel mt" id="clientsellers"></section><section class="panel mt" id="clientlinks"></section>'}
        <div id="paybox">${payBox(c)}</div>
        ${ME.is_seller ? "" : `<div class="mt"><button class="btn ghost" id="lifecycle">${c.state === "Encerrado" ? "Reativar" : "Inativar"} cliente</button></div>`}
        <div id="statehistory" class="muted small mt">${(c.state_history || []).map((e) => `<p>${esc(clientStateLabel(e.state))} · ${esc(fmtDate(e.at))} · ${esc(e.account_name || "Sistema")}</p>`).join("")}</div></aside>
    </div></div>`;
  const root = app.firstElementChild;  // off the page once the person leaves this client
  const drawPay = () => { if (!root.isConnected) return; $("#paybox").innerHTML = payBox(c); bindPayBox(c, (fresh) => { c = { ...c, ...fresh }; drawPay(); }); };
  bindPayBox(c, (fresh) => { c = { ...c, ...fresh }; drawPay(); });
  const save = async (patch, el) => {
    try {
      c = { ...c, ...(await api("PATCH", `/api/clients/${c.id}`, patch)) };
      track("client_saved", { new: false });
      if (!root.isConnected) return true;
      if (Object.hasOwn(patch, "state")) { await viewClient(_q, id, root); toast("Salvo"); return true; }
      $("#cname").innerHTML = `${esc(c.name)} <span class="state ${esc(c.state)}">${esc(clientStateLabel(c.state))}</span>`;
      $(".clientbox").innerHTML = `<div class="panel-head"><h3>Atalhos</h3></div>${clientRows(c)}`;
      bindCopy($(".clientbox"));
      drawPay();
      if (el) { el.classList.remove("saved-flash"); void el.offsetWidth; el.classList.add("saved-flash"); }
      toast("Salvo");
      return true;
    } catch (e) { toast(e.message, true); return false; }
  };
  // not saved: back to what the server has, as on the request (typed text stays)
  $$("[data-f]").forEach((el) => el.addEventListener("change", async () => {
    if (!await save({ [el.dataset.f]: el.value }, el) && el.matches("select, [type=date]")) el.value = c[el.dataset.f] ?? "";
  }));
  $$("[data-seg]").forEach((s) => s.addEventListener("click", async (e) => {
    const b = e.target.closest("button");
    if (!b || b.classList.contains("on")) return;
    segOn(s, b.dataset.v);
    await save({ [s.dataset.seg]: b.dataset.v });
    segOn(s, c[s.dataset.seg]);  // what the server has now, saved or not
  }));
  $("#lifecycle")?.addEventListener("click", () => changeClientState(c, () => viewClient(_q, id, root)));
  bindCopy(app);
  loadClientMeta(c);
  if (!ME.is_seller) loadClientAccess(c).catch((e) => toast(e.message, true));
  clientSummary(c, readPeriod(new URLSearchParams())).catch((e) => toast(e.message, true));
}

// Access is explicit rather than autosaved: both actions can expose existing history.
async function loadClientAccess(c) {
  const sellersBox = $("#clientsellers"), linksBox = $("#clientlinks");
  const [access, accounts] = await Promise.all([
    api("GET", `/api/clients/${c.id}/sellers`),
    api("GET", `/api/clients/${c.id}/meta-accounts`),
  ]);
  if (!sellersBox?.isConnected || !linksBox?.isConnected) return;
  const assigned = access.assigned.map((s) => s.id);
  const people = [...access.available, ...access.assigned.filter((s) => !access.available.some((a) => a.id === s.id))];
  sellersBox.innerHTML = `<h3>Acesso de parceiros</h3><p class="muted small">Quem pode acompanhar este cliente e todo o histórico dele.</p>
    <form id="selleraccess">${people.length ? people.map((s) => `<label class="row-gap mt"><input type="checkbox" name="seller" value="${s.id}" ${assigned.includes(s.id) ? "checked" : ""}>${esc(s.name || "Acesso encerrado")}${access.available.some((a) => a.id === s.id) ? "" : " (indisponível)"}</label>`).join("") : '<p class="muted small">Nenhum parceiro disponível nesta equipe.</p>'}
    ${people.length ? '<button class="btn mt" type="submit">Salvar acesso</button>' : ""}</form>`;
  $("#selleraccess").addEventListener("submit", (e) => {
    e.preventDefault();
    const selected = $$('#selleraccess input:checked').map((el) => Number(el.value));
    const removed = assigned.some((id) => !selected.includes(id));
    confirmClientAccess("Alterar acesso de parceiros?", `Os parceiros selecionados terão acesso a todo o histórico deste cliente, incluindo pedidos, comentários, arquivos e campanhas.${removed ? " Os links públicos de relatórios deste cliente serão revogados ao remover o acesso de um parceiro." : ""}`, "Confirmar acesso", async () => {
      await api("PUT", `/api/clients/${c.id}/sellers`, { accounts: selected, expected: assigned, confirm_history: true });
      toast("Acesso salvo");
      if (sellersBox.isConnected) await loadClientAccess(c);
    });
  });
  linksBox.innerHTML = `<h3>Contas vinculadas</h3><p class="muted small">O vínculo inclui o histórico de campanhas da conta. O ID no cadastro é só uma referência.</p>
    ${accounts.linked.map((a) => `<div class="metaacc"><b>${esc(a.name)}</b><div class="muted small">${esc(a.id)}</div><button class="btn ghost mt" data-unlink="${esc(a.id)}" aria-label="Desvincular ${esc(a.name)}">Desvincular</button></div>`).join("") || '<p class="muted small">Nenhuma conta vinculada.</p>'}
    ${accounts.available.length ? `<form id="metalink"><label class="field" for="availableaccount">Conta disponível</label><select class="input" id="availableaccount" required><option value="">Escolha uma conta</option>${accounts.available.map((a) => `<option value="${esc(a.id)}">${esc(a.name)} (${esc(a.id)})</option>`).join("")}</select><button class="btn mt" type="submit">Vincular conta</button></form>` : '<p class="muted small">Nenhuma conta disponível. Um administrador pode atualizar as contas em Configurações → Meta.</p>'}`;
  const link = (aid, linked) => confirmClientAccess(linked ? "Vincular conta da Meta?" : "Desvincular conta da Meta?",
    linked ? "Todo o histórico de campanhas desta conta ficará disponível neste cliente, inclusive para os parceiros com acesso. Confirme que a conta pertence a este cliente."
      : "As campanhas desta conta deixarão de aparecer neste cliente. Os links públicos dos relatórios dessas campanhas serão revogados. Nada muda na Meta.",
    linked ? "Confirmar vínculo" : "Confirmar desvínculo", async () => {
      await api("PUT", `/api/clients/${c.id}/meta-accounts/${aid}`, { linked, confirm_history: true });
      toast(linked ? "Conta vinculada" : "Conta desvinculada");
      if (linksBox.isConnected) { await loadClientAccess(c); loadClientMeta(c); clientSummary(c, readPeriod(new URLSearchParams())).catch((e) => toast(e.message, true)); }
    });
  $("#metalink")?.addEventListener("submit", (e) => { e.preventDefault(); link($("#availableaccount").value, true); });
  $$('[data-unlink]', linksBox).forEach((b) => b.addEventListener("click", () => link(b.dataset.unlink, false)));
}

function confirmClientAccess(title, text, action, save) {
  const modal = $("#modal"), previous = document.activeElement;
  modal.innerHTML = `<form class="panel" role="dialog" aria-modal="true" aria-labelledby="access-title"><h2 id="access-title">${esc(title)}</h2><p>${esc(text)}</p><div class="actions"><button class="btn ghost" type="button" data-cancel>Cancelar</button><button class="btn primary" type="submit">${esc(action)}</button></div></form>`;
  modal.hidden = false;
  const form = $("form", modal), cancel = $('[data-cancel]', modal), go = $('[type=submit]', modal);
  const close = () => { modal.hidden = true; modal.innerHTML = ""; previous?.focus(); };
  cancel.focus();
  cancel.onclick = close;
  form.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !go.disabled) { e.preventDefault(); close(); }
    if (e.key === "Tab") { e.preventDefault(); (document.activeElement === cancel ? go : cancel).focus(); }
  });
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (go.disabled) return;
    go.disabled = cancel.disabled = true;
    try { await save(); close(); }
    catch (err) { toast(err.message, true); go.disabled = cancel.disabled = false; }
  });
}

// Resumo do período: what was done for the client and what came of it, for a renewal talk.
// The numbers are the client's Visão geral row (the same rules and the same period picker);
// the pedidos are the ones finished in the period, newest first.
let clientSummarySeq = 0;
async function clientSummary(c, st) {
  const box = $("#cresumo");
  if (!box) return;
  const seq = ++clientSummarySeq;
  const [since, until] = periodDates(st.p, st);
  const doc = metaVisible() ? await api("GET", `/api/campaigns/overview?since=${since}&until=${until}`) : null;
  if (!box.isConnected || seq !== clientSummarySeq) return;  // left the page or picked another period
  const row = doc?.clients.find((x) => x.id === c.id);
  const done = c.requests.filter((r) => r.status === "done" && r.done_on >= since && r.done_on <= until)
    .sort((a, b) => b.done_on.localeCompare(a.done_on) || b.id - a.id);
  box.innerHTML = `${periodPicker(st)}
    ${row ? `<div class="orows">${overviewRow(row, doc)}</div>` : ""}
    <h3 class="small muted">Concluído no período</h3>
    ${done.length ? `<ul class="cdone">${done.map((r) => `<li><a href="#/pedido/${r.id}"><span class="muted">${esc(shortDay(r.done_on))}</span>${r.kind ? `<span class="tag">${esc(r.kind)}</span>` : ""}<span class="grow">${esc(r.what)}</span></a></li>`).join("")}</ul>`
      : `<p class="muted small">Nenhum pedido concluído no período.</p>`}`;
  savePeriod(st);
  bindPeriod(st, () => clientSummary(c, st));
}

function changeClientState(c, refresh) {
  const inactive = c.state === "Encerrado";
  const verb = inactive ? "Reativar" : "Inativar";
  const m = $("#modal");
  m.innerHTML = `<form class="panel" id="clientstate"><h2>${verb} ${esc(c.name)}?</h2>
    <p>${inactive ? "O cliente volta a receber novos pedidos e pode iniciar um novo ciclo de cobrança." : "Os pagamentos e todo o histórico ficam guardados. A cobrança atual é encerrada e novos trabalhos ficam bloqueados. Resolva antes as publicações agendadas. Anúncios na Meta continuam como estão."}</p>
    <div class="actions"><button type="button" class="btn ghost" data-a="cancel">Cancelar</button><button class="btn primary">${verb}</button></div></form>`;
  m.hidden = false;
  const f = $("#clientstate");
  const go = $("button:not([data-a])", f);
  const close = () => { m.hidden = true; m.innerHTML = ""; };
  go.focus();
  m.onclick = (e) => { if (e.target === m || e.target.dataset.a === "cancel") close(); };
  f.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (go.disabled) return;
    go.disabled = true;
    try {
      await api("PATCH", `/api/clients/${c.id}`, { state: inactive ? "Ativo" : "Encerrado" });
      close();
      await refresh();
      toast(inactive ? "Cliente reativado" : "Cliente inativado; histórico preservado");
    } catch (err) { toast(err.message, true); go.disabled = false; }
  });
}
