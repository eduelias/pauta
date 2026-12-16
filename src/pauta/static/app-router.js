"use strict";
// Pauta: the hash router and start-up; loaded last, after every screen it routes to.
// Shares app.js's globals; index.html loads it after app.js.

// ---------- router ------------------------------------------------------------------------

const ROUTES = [
  [/^\/?(?:painel)?$/, viewDash],
  [/^\/quadro$/, viewBoard],
  [/^\/pedidos$/, viewList],
  [/^\/pedido\/(\d+)$/, viewRequest],
  [/^\/novo(?:\/(\d+))?$/, viewNew],
  [/^\/clientes$/, viewClients],
  [/^\/cliente\/novo$/, viewNewClient],
  [/^\/cliente\/(\d+)$/, viewClient],
  [/^\/financeiro$/, viewFinance],
  [/^\/campanhas$/, viewCampaigns],
  [/^\/campanhas\/geral$/, viewOverview],
  [/^\/campanha\/(\d+)$/, viewCampaign],
  [/^\/relatorio\/(\d+)$/, viewReport],
  [/^\/relatorio\/cliente\/(\d+)$/, viewClientReport],
  [/^\/publicacoes$/, viewPublishing],
  [/^\/publicacoes\/(nova|\d+)$/, viewPost],
  [/^\/configuracoes$/, viewSettings],
  [/^\/perfil$/, viewProfile],
];

function hashParts() {
  const raw = (location.hash || "#/").slice(1);
  const [path, query] = raw.split("?");
  return { path: path || "/", query: new URLSearchParams(query || "") };
}

// the screen's name for the usage log (decision 11): the first segment, never an id
function screenName(path) {
  if (path === "/") return "painel";
  const [, a, b] = path.split("/");
  return a === "cliente" && b === "novo" ? "cliente_novo" : a;
}

const SCREEN_TITLES = {
  painel: "Painel", quadro: "Quadro", pedidos: "Pedidos", pedido: "Pedido", novo: "Novo pedido",
  clientes: "Clientes", cliente: "Cliente", cliente_novo: "Novo cliente", financeiro: "Financeiro",
  campanhas: "Campanhas", campanha: "Campanha", relatorio: "Relatório", publicacoes: "Publicações",
  configuracoes: "Configurações", perfil: "Perfil", entrar: "Entrar", mudar: "Mudar de endereço",
};
let PREV_NAV = null;  // where the user came from before opening a detail screen
const BACK_LABELS = { quadro: "Quadro", painel: "Painel", pedidos: "Pedidos", cliente: "Cliente" };
function enterScreen(name) {
  const from = USAGE.screen;
  if (from && from !== name && from in BACK_LABELS) PREV_NAV = { screen: from, hash: PREV_HASH || `#/${from === "painel" ? "" : from}`, label: BACK_LABELS[from] };
  USAGE.screen = name;
  document.title = SCREEN_TITLES[name] ? `${SCREEN_TITLES[name]} · Pauta` : "Pauta · os pedidos do time, num lugar só";
  if (name !== from) track("screen", { from });
}
let PREV_HASH = "";

async function route() {
  const { path, query } = hashParts();
  // the server asked for a reload while this tab was on a form or a board: now is the time
  if (MUST_RELOAD && BOOT && reloadNow()) return;
  if (path === "/equipe" || path.startsWith("/equipe/")) {
    // the tab's name up to 1.6: bookmarks, Meta's way back and old links land on the new one
    const q = query.toString();
    history.replaceState(null, "", `#/configuracoes${path.slice(7)}${q ? "?" + q : ""}`);
    return route();
  }
  if (path.startsWith("/entrar/")) { enterScreen("entrar"); return showJoin(path.slice(8)); }
  if (path.startsWith("/mudar/")) { enterScreen("mudar"); return showMove(path.slice(7)); }
  if (ME.auth && !ME.logged_in) { enterScreen("entrar"); return showGate(); }
  // signed in without the boot data, e.g. the page was opened on an invite link: load it first
  if (!BOOT) return enter();
  $("#gate").hidden = true;
  $("#shell").hidden = false;
  $(".menu")?.remove();
  // the client's report is a screen to print: no sidebar, top bar or tab bar around it
  document.body.classList.toggle("report", /^\/relatorio\//.test(path));
  markNav();
  for (const [re, view] of ROUTES) {
    const m = path.match(re);
    if (m) {
      const seq = ++NAV_SEQ;
      enterScreen(screenName(path));
      PREV_HASH = location.hash || "#/";
      app.innerHTML = spinner();
      LOADING++;
      try {
        await view(query, ...m.slice(1));
        app.firstElementChild?.classList.add("fadein");
        addMoveBar();
        addUpdateBar();
      } catch (e) {
        if (e instanceof Stale || seq !== NAV_SEQ) return;  // a newer screen owns #app now
        document.body.classList.remove("report");  // an error screen keeps its navigation
        // the menu item of the screen you are on does not navigate: the way to ask again is here
        // (not for a 4xx: asking again for a request that is not there gives the same answer)
        const again = e.status >= 400 && e.status < 500 ? "" : `<div class="mt"><button class="btn" id="retry">Tentar de novo</button></div>`;
        app.innerHTML = `<div class="empty"><span class="big">😕</span>${esc(e.message)}${again}</div>`;
        $("#retry")?.addEventListener("click", () => route());
      } finally { LOADING--; }
      if (seq === NAV_SEQ) window.scrollTo(0, 0);
      return;
    }
  }
  location.hash = "#/";
}

async function loadReqs() {
  REQS = await api("GET", "/api/requests");
  renderShell();
  return REQS;
}

// ---------- start -------------------------------------------------------------------------------

async function enter() {
  BOOT = await api("GET", "/api/boot");
  ME = BOOT.me;
  if (!USAGE.opened) {  // once per page load, when the version is known
    USAGE.opened = true;
    const theme = matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
    track("app_open", { version: BOOT.version || "", theme, ...(startScreen() && { start: startScreen() }) });
  }
  // opened without an address of its own: the screen the person chose on Perfil, in place
  // of the Painel (replaceState: Back doesn't return to an address that would come here again)
  if (hashParts().path === "/" && startScreen()) history.replaceState(null, "", `#/${startScreen()}`);
  renderShell();
  pushResume().catch(() => {});  // not worth a message: Perfil shows how it stands
  await route();
}

async function start() {
  ME = await api("GET", "/api/me");
  USAGE.dev = deviceClass();
  const open = () => /^\/(entrar|mudar)\//.test(hashParts().path);
  window.addEventListener("hashchange", () => (ME.logged_in || open()) ? route() : showGate());
  // a tap on a notification while the Pauta is open: the worker (sw.js) names the request
  navigator.serviceWorker?.addEventListener("message", (e) => { if (String(e.data?.go || "").startsWith("#/")) location.hash = e.data.go; });
  if (open()) return route();
  if (!ME.logged_in) { enterScreen("entrar"); return showGate(); }
  await enter();
}

start().catch((e) => { document.body.innerHTML = `<p style="padding:40px;font-family:sans-serif">A Pauta não carregou: ${esc(e.message)}</p>`; });
