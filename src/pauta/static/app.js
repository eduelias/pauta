"use strict";
// Pauta: one small single-page app. Routes are #/..., data comes from /api, nothing else.
// This file is the shared part (helpers, the shell); the screens are app-<area>.js and the
// router is app-router.js, loaded in that order by index.html (one global scope, no modules).

const $ = (s, root = document) => root.querySelector(s);
const $$ = (s, root = document) => [...root.querySelectorAll(s)];
const app = $("#app");
let ME = null;        // /api/me
let BOOT = null;      // {me, options, members, avatars, files, finance, meta}
let REQS = null;      // last /api/requests, for the nav counter

// ---------- small helpers ---------------------------------------------------------------

const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

// Every navigation gets a number. A screen's GET that answers after the user has already
// moved on is dropped (Stale) instead of drawing the old screen over the new one.
let NAV_SEQ = 0, LOADING = 0;
class Stale extends Error {}

// A screen tidying its own address (its filter, its period) with replaceState. The hash
// changes the moment the person taps a link, but the router only hears of it a tick later
// (hashchange is queued), and a list whose data arrives in between has no way to know it
// is stale: NAV_SEQ hasn't moved yet. Writing its address then would put the old hash back
// and the router would follow it, so the tap is lost. So a screen only rewrites the
// address while the address is still its own (the same path, whatever the query).
const hashPath = (hash) => (hash || "#/").slice(1).split("?")[0] || "/";
const onScreen = (hash) => hashPath(location.hash) === hashPath(hash);
function keepHash(hash) {
  if (onScreen(hash)) history.replaceState(null, "", hash);
}
// The same goes for what a screen draws when an answer comes late. A screen that asks for
// its data again by itself (another period, the board after a drop) is outside the
// router's numbering: it draws only while the address is still its own (`onScreen`). A
// part of a screen redrawn after a save or an upload keeps a node from when the screen
// was drawn and stops once that node is off the page (`isConnected`): looked up by id, the
// answer would land on the next request's timeline, or on nothing at all.

// No answer at all (no signal, the server away). The browser's own error is in English
// ("Failed to fetch", "Load failed"): every toast and the error screen say this one.
const offline = () => Object.assign(new Error("a conexão caiu; tente de novo"), { status: 0 });

async function api(method, path, body) {
  const nav = LOADING && method === "GET" ? NAV_SEQ : null;
  const opts = { method, headers: {} };
  if (body !== undefined) {
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(body);
  }
  const t0 = performance.now();
  let res;
  try { res = await fetch(path, opts); }
  catch (e) { trackApi(method, path, 0, performance.now() - t0); throw offline(); }
  const doc = await res.json().catch(() => ({}));
  trackApi(method, path, res.status, performance.now() - t0);
  noteServer(res.headers, nav !== null);
  if (res.status === 401 && ME?.auth && !path.startsWith("/api/passkey")) {
    ME.logged_in = false;
    showGate();
  }
  if (nav !== null && nav !== NAV_SEQ) throw new Stale(path);
  if (!res.ok) {
    const err = new Error(doc.error || res.statusText);
    err.status = res.status;
    err.reason = doc.reason;  // Meta's fixed code ("busy", "revoked"...), when the server gives one
    throw err;
  }
  return doc;
}

// A tab stays open for days and keeps running the code it loaded. Every API answer names
// the server's version and its reload mark, and the page compares them with its boot data:
// - another version: a release went out since. A bar on every screen offers the reload,
//   and the page waits for the person (a form may be half filled).
// - another mark: the server wants this page gone (`pauta reload`, or a release that no
//   longer works with it). It reloads by itself, but only where nothing is lost: as a
//   screen loads (the address is already the new screen's), so at the next change of
//   screen at the latest. Until then the same bar shows.
let STALE = false;
let MUST_RELOAD = false;
function noteServer(headers, loadingScreen) {
  if (!BOOT) return;
  const mark = headers.get("X-Pauta-Reload");
  const version = headers.get("X-Pauta-Version");
  if (mark && BOOT.reload && mark !== BOOT.reload) MUST_RELOAD = true;
  if (!MUST_RELOAD && (!version || !BOOT.version || version === BOOT.version)) return;
  STALE = true;
  if (MUST_RELOAD && loadingScreen && reloadNow()) throw new Stale("reload");
  addUpdateBar();
}

// The reload the server asked for. Once a minute at most per tab, so a mark that never
// settles can't spin the page: past that the bar stays and the person decides.
function reloadNow() {
  try {
    const last = Number(sessionStorage.getItem("pauta_reloaded")) || 0;
    if (Date.now() - last < 60_000) return false;
    sessionStorage.setItem("pauta_reloaded", String(Date.now()));
  } catch { /* no storage (private mode): the reload still happens */ }
  location.reload();  // "pagehide" sends what the usage log still holds
  return true;
}

function addUpdateBar() {
  if (!STALE || $("#updatebar") || $("#shell").hidden) return;
  app.insertAdjacentHTML("afterbegin", `<div class="movebar" id="updatebar" role="status">
    <div><b>A Pauta foi atualizada</b><span>Recarregue a página para usar a versão nova.</span></div>
    <button class="btn primary" id="reloadme">Recarregar</button></div>`);
  $("#reloadme").addEventListener("click", () => location.reload());
}

let toastTimer;
function toast(msg, err = false) {
  const t = $("#toast");
  t.textContent = msg;
  t.className = "toast" + (err ? " err" : "");
  t.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { t.hidden = true; }, err ? 4200 : 2200);
  if (err) track("error_shown", errorClass());
}

// Escape leaves a dialog, as a tap on its Cancelar (or "Agora não") does
document.addEventListener("keydown", (e) => { if (e.key === "Escape") $("#modal [data-a=cancel]")?.click(); });

// Opens html inside #modal as an accessible dialog; returns close(), which restores focus.
function openModal(html) {
  const m = $("#modal"), prev = document.activeElement;
  m.innerHTML = html;
  const box = m.firstElementChild;
  if (box) { box.setAttribute("role", "dialog"); box.setAttribute("aria-modal", "true"); }
  m.hidden = false;
  return () => { m.hidden = true; m.innerHTML = ""; m.onclick = null; prev?.focus?.(); };
}

// ---------- usage log (decision 11) -------------------------------------------------------------
// What the team does in the app, for `pauta usage`: event names and prop keys from a fixed
// table (the server drops the rest), the account id (never a name), nothing from the team's
// data. Events queue here and leave in batches: every 10 s, when the tab hides, on unload.

const USAGE = { queue: [], timer: null, screen: "", dev: "", lastErr: null };
const USAGE_FLUSH_MS = 10000, USAGE_BATCH = 50, USAGE_QUEUE_MAX = 200;

// phone/standalone/390x840/ios: form factor, installed or not, viewport to 10 px, platform
// class. Never the user agent string.
function deviceClass() {
  const w = Math.round(innerWidth / 10) * 10, h = Math.round(innerHeight / 10) * 10;
  const standalone = matchMedia("(display-mode: standalone)").matches || navigator.standalone === true;
  const plat = String(navigator.userAgentData?.platform || navigator.platform || "").toLowerCase();
  const touch = navigator.maxTouchPoints > 1;
  const os = /iphone|ipad|ipod|ios/.test(plat) || (/mac/.test(plat) && touch) ? "ios"
    : /android/.test(plat) ? "android" : /mac/.test(plat) ? "mac" : /win/.test(plat) ? "win"
    : /linux|cros/.test(plat) ? "linux" : "other";
  return `${w < 768 ? "phone" : "desktop"}/${standalone ? "standalone" : "browser"}/${w}x${h}/${os}`;
}

function track(e, p = {}) {
  if (USAGE.queue.length >= USAGE_QUEUE_MAX) USAGE.queue.shift();
  USAGE.queue.push({ t: Date.now(), e, s: USAGE.screen, p });
  if (!USAGE.timer) USAGE.timer = setTimeout(() => flushUsage(), USAGE_FLUSH_MS);
}

// one batch; `unload` sends it as a beacon (the page is going away). Nothing leaves before
// the account is known: the route needs a session, and an event is always for an account.
function flushUsage(unload = false) {
  clearTimeout(USAGE.timer);
  USAGE.timer = null;
  if (!USAGE.queue.length || !ME || (ME.auth && !ME.logged_in)) return;
  const events = USAGE.queue.splice(0, USAGE_BATCH);
  if (USAGE.queue.length) USAGE.timer = setTimeout(() => flushUsage(), 1000);
  const body = JSON.stringify({ events, dev: USAGE.dev });
  if (unload && navigator.sendBeacon) {
    navigator.sendBeacon("/api/usage", new Blob([body], { type: "application/json" }));
    return;
  }
  fetch("/api/usage", { method: "POST", headers: { "Content-Type": "application/json" }, body, keepalive: true })
    .catch(() => {});
}
document.addEventListener("visibilitychange", () => { if (document.visibilityState === "hidden") flushUsage(true); });
window.addEventListener("pagehide", () => flushUsage(true));

// the route pattern of an API path (`/api/requests/{id}`), never the ids or tokens in it
const routePattern = (path) => path.split("?")[0].split("/")
  .map((seg) => /^\d+$/.test(seg) || /^act_\d+$/.test(seg) ? "{id}" : seg.length > 16 ? "{param}" : seg).join("/");

// every API call's outcome: kept as an `api_slow` row only when slow (> 1.5 s) or failed
function trackApi(method, path, status, ms) {
  const route = routePattern(path);
  if (status === 0 || status >= 400) USAGE.lastErr = { status, route, method, at: Date.now() };
  if (ms > 1500 || status === 0 || status >= 400) track("api_slow", { route, ms: Math.round(ms), status, method });
}

// an error toast's class, from the API error just before it (within 3 s), else a client-side
// check (an empty file, a form field): validation, network, auth, drive, server. With the
// call that failed (its method, route pattern and status), or, when no call failed, the
// form the person was on (its id, else the screen), so `pauta usage` can say which form
// fails and not just "validation"
function errorClass() {
  const e = USAGE.lastErr;
  if (!e || Date.now() - e.at > 3000) return { msg: "validation", form: formHere() };
  const msg = e.status === 0 ? "network" : e.status === 401 || e.status === 403 ? "auth"
    : /\/files|\/onedrive|\/share/.test(e.route) ? "drive" : e.status >= 500 ? "server" : "validation";
  return { msg, status: e.status, route: e.route, method: e.method };
}
// the form in use: the focused field's, else the one in the modal, else the screen's first;
// its id (or "form" when it has none), else the screen name. Never a field's value.
function formHere() {
  const f = document.activeElement?.closest?.("form") || $("#modal form") || $("form", app);
  return f ? f.id || "form" : USAGE.screen || "";
}

const ICONS = {
  dash: '<rect x="3" y="3" width="7" height="9" rx="1.5"/><rect x="14" y="3" width="7" height="5" rx="1.5"/><rect x="14" y="12" width="7" height="9" rx="1.5"/><rect x="3" y="16" width="7" height="5" rx="1.5"/>',
  board: '<rect width="18" height="18" x="3" y="3" rx="2"/><path d="M8 7v7M12 7v4M16 7v9"/>',
  list: '<path d="M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01"/>',
  grid: '<rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/>',
  up: '<path d="M12 19V5M6 11l6-6 6 6"/>',
  down: '<path d="M12 5v14M18 13l-6 6-6-6"/>',
  clients: '<path d="M6 22V4a2 2 0 0 1 2-2h8a2 2 0 0 1 2 2v18Z"/><path d="M6 12H4a2 2 0 0 0-2 2v6a2 2 0 0 0 2 2h2M18 9h2a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2h-2M10 6h4M10 10h4M10 14h4M10 18h4"/>',
  team: '<path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M22 21v-2a4 4 0 0 0-3-3.87M16 3.13a4 4 0 0 1 0 7.75"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  search: '<circle cx="11" cy="11" r="7"/><path d="m21 21-4.3-4.3"/>',
  cal: '<rect x="3" y="4" width="18" height="18" rx="2"/><path d="M16 2v4M8 2v4M3 10h18"/>',
  link: '<path d="M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71"/><path d="M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71"/>',
  msg: '<path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/>',
  check: '<path d="M20 6 9 17l-5-5"/>',
  bell: '<path d="M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9"/><path d="M10.3 21a1.94 1.94 0 0 0 3.4 0"/>',
  key: '<circle cx="7.5" cy="15.5" r="5.5"/><path d="m21 2-9.6 9.6M15.5 7.5l3 3L22 7l-3-3"/>',
  logout: '<path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4"/><path d="m16 17 5-5-5-5M21 12H9"/>',
  at: '<circle cx="12" cy="12" r="4"/><path d="M16 8v5a3 3 0 0 0 6 0v-1a10 10 0 1 0-4 8"/>',
  folder: '<path d="M4 20h16a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.93a2 2 0 0 1-1.66-.9l-.82-1.2A2 2 0 0 0 7.93 3H4a2 2 0 0 0-2 2v13c0 1.1.9 2 2 2Z"/>',
  hash: '<path d="M4 9h16M4 15h16M10 3 8 21M16 3l-2 18"/>',
  user: '<circle cx="12" cy="8" r="4"/><path d="M4 21v-1a6 6 0 0 1 6-6h4a6 6 0 0 1 6 6v1"/>',
  edit: '<path d="M17 3a2.85 2.83 0 1 1 4 4L7.5 20.5 2 22l1.5-5.5Z"/>',
  back: '<path d="m15 18-6-6 6-6"/>',
  download: '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><path d="m7 10 5 5 5-5M12 15V3"/>',
  play: '<path d="m6 3 14 9-14 9Z"/>',
  send: '<path d="m22 2-7 20-4-9-9-4Z"/><path d="M22 2 11 13"/>',
  swap: '<path d="M21 12a9 9 0 1 1-3-6.7L21 8"/><path d="M21 3v5h-5"/>',
  shield: '<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/>',
  target: '<circle cx="12" cy="12" r="10"/><circle cx="12" cy="12" r="6"/><circle cx="12" cy="12" r="2"/>',
  image: '<rect x="3" y="3" width="18" height="18" rx="2"/><circle cx="9" cy="9" r="2"/><path d="m21 15-3.09-3.09a2 2 0 0 0-2.82 0L6 21"/>',
  trash: '<path d="M3 6h18M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/>',
  ext: '<path d="M15 3h6v6M10 14 21 3M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/>',
  wa: '<path d="M3 21l1.65-3.8a9 9 0 1 1 3.4 2.9L3 21"/><path d="M9 10a.5.5 0 0 0 1 0V9a.5.5 0 0 0-1 0v1a5 5 0 0 0 5 5h1a.5.5 0 0 0 0-1h-1a.5.5 0 0 0 0 1"/>',
  wa_off: '<path d="M3 21l1.65-3.8a9 9 0 0 1 1.6-10.1M9.5 3.4a9 9 0 0 1 11.1 11.1M17.3 17.3a9 9 0 0 1-9.2 1.9L3 21M2 2l20 20"/>',
  eye: '<path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7-10-7-10-7Z"/><circle cx="12" cy="12" r="3"/>',
  eye_off: '<path d="M10.7 5.1A10.4 10.4 0 0 1 12 5c7 0 10 7 10 7a13.2 13.2 0 0 1-1.7 2.6M6.6 6.6A13.5 13.5 0 0 0 2 12s3 7 10 7a9.7 9.7 0 0 0 5.4-1.6M14.1 14.1a3 3 0 1 1-4.2-4.2M2 2l20 20"/>',
  clip: '<path d="m21.44 11.05-9.19 9.19a6 6 0 0 1-8.49-8.49l8.57-8.57A4 4 0 1 1 18 8.84l-8.59 8.57a2 2 0 0 1-2.83-2.83l8.49-8.48"/>',
  upload: '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><path d="m17 8-5-5-5 5M12 3v12"/>',
  cloud: '<path d="M17.5 19H9a7 7 0 1 1 6.71-9h1.79a4.5 4.5 0 1 1 0 9Z"/>',
  file: '<path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8Z"/><path d="M14 3v5h5"/>',
  money: '<rect x="2" y="6" width="20" height="12" rx="2"/><circle cx="12" cy="12" r="3"/><path d="M6 12h.01M18 12h.01"/>',
  sparkle: '<path d="m12 3-1.9 5.8a2 2 0 0 1-1.3 1.3L3 12l5.8 1.9a2 2 0 0 1 1.3 1.3L12 21l1.9-5.8a2 2 0 0 1 1.3-1.3L21 12l-5.8-1.9a2 2 0 0 1-1.3-1.3Z"/>',
  chart: '<path d="M3 3v18h18"/><path d="m7 15 4-5 4 3 5-7"/>',
  gear: '<path d="M12.22 2h-.44a2 2 0 0 0-2 2v.18a2 2 0 0 1-1 1.73l-.43.25a2 2 0 0 1-2 0l-.15-.08a2 2 0 0 0-2.73.73l-.22.38a2 2 0 0 0 .73 2.73l.15.1a2 2 0 0 1 1 1.72v.51a2 2 0 0 1-1 1.74l-.15.09a2 2 0 0 0-.73 2.73l.22.38a2 2 0 0 0 2.73.73l.15-.08a2 2 0 0 1 2 0l.43.25a2 2 0 0 1 1 1.73V20a2 2 0 0 0 2 2h.44a2 2 0 0 0 2-2v-.18a2 2 0 0 1 1-1.73l.43-.25a2 2 0 0 1 2 0l.15.08a2 2 0 0 0 2.73-.73l.22-.39a2 2 0 0 0-.73-2.73l-.15-.08a2 2 0 0 1-1-1.74v-.5a2 2 0 0 1 1-1.74l.15-.09a2 2 0 0 0 .73-2.73l-.22-.38a2 2 0 0 0-2.73-.73l-.15.08a2 2 0 0 1-2 0l-.43-.25a2 2 0 0 1-1-1.73V4a2 2 0 0 0-2-2z"/><circle cx="12" cy="12" r="3"/>',
  menu: '<path d="M4 7h16M4 12h16M4 17h16"/>',
  x: '<path d="M18 6 6 18M6 6l12 12"/>',
};
const icon = (name, cls = "") => `<svg class="i ${cls}" viewBox="0 0 24 24" aria-hidden="true">${ICONS[name] || ""}</svg>`;

// Optional theme override stored in localStorage ("light" | "dark" | "" = system).
function readTheme() {
  try { const t = localStorage.getItem("pauta.theme") || ""; return t === "light" || t === "dark" ? t : ""; }
  catch { return ""; }
}
function applyTheme(t) {
  const clean = t === "light" || t === "dark" ? t : "";
  if (clean) document.documentElement.dataset.theme = clean;
  else delete document.documentElement.dataset.theme;
  try { if (clean) localStorage.setItem("pauta.theme", clean); else localStorage.removeItem("pauta.theme"); } catch { /* private mode */ }
}
applyTheme(readTheme());

function hue(s) {
  let h = 0;
  for (const c of String(s)) h = (h * 31 + c.codePointAt(0)) % 360;
  return h;
}
function initials(name) {
  const parts = String(name || "?").replace(/[^\p{L}\p{N} ]/gu, " ").trim().split(/\s+/);
  return ((parts[0]?.[0] || "?") + (parts.length > 1 ? parts[parts.length - 1][0] : "")).toUpperCase();
}
// people may have a Gravatar: d=blank returns a transparent image when there is none,
// so the initials underneath show through without any error handling
const avatar = (name, cls = "", grav = "") => `<span class="avatar ${cls}" style="--h:${hue(name)}">${esc(initials(name))}${
  /^[0-9a-f]{64}$/.test(grav || "") ? `<img src="https://gravatar.com/avatar/${grav}?s=112&d=blank" alt="" loading="lazy">` : ""}</span>`;
const personAvatar = (id, name, cls = "round") => avatar(name, cls, BOOT?.avatars?.[id]);
const firstName = (n) => String(n || "").split(" ")[0];

// dates: requests carry plain YYYY-MM-DD; timestamps are UTC "YYYY-MM-DD HH:MM:SS"
function todayISO() {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}
function addDays(iso, n) {
  const d = new Date(iso + "T12:00:00");
  d.setDate(d.getDate() + n);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}
const daysUntil = (iso) => Math.round((Date.parse(iso + "T00:00:00Z") - Date.parse(todayISO() + "T00:00:00Z")) / 86400000);
const fmtDate = (iso, opts = { day: "numeric", month: "short" }) => iso ? new Date(iso + "T12:00:00").toLocaleDateString("pt-BR", opts).replace(".", "") : "";
const stamp = (s) => new Date(/(Z|[+-]\d\d:?\d\d)$/.test(String(s)) ? String(s) : String(s).replace(" ", "T") + "Z");
function ago(s) {
  const sec = (Date.now() - stamp(s)) / 1000;
  if (sec < 60) return "agora";
  if (sec < 3600) return `há ${Math.floor(sec / 60)} min`;
  if (sec < 86400) return `há ${Math.floor(sec / 3600)} h`;
  const d = Math.floor(sec / 86400);
  if (d < 7) return d === 1 ? "ontem" : `há ${d} dias`;
  return stamp(s).toLocaleDateString("pt-BR", { day: "numeric", month: "short" }).replace(".", "");
}
// a currency code Intl doesn't know (Meta's data, not ours) must not break the card
const centsMoney = (c, cur) => {
  if (c == null) return "—";
  try { return new Intl.NumberFormat("pt-BR", { style: "currency", currency: cur || "BRL" }).format(c / 100); }
  catch (e) { return `${cur || "BRL"} ${(c / 100).toFixed(2)}`; }
};
const count = (n) => new Intl.NumberFormat("pt-BR").format(n || 0);
const money = (n, cur) => n == null || n === "" ? "" : Number(n).toLocaleString("pt-BR", { style: "currency", currency: cur || BOOT?.finance?.currency || "BRL", maximumFractionDigits: Number(n) % 1 ? 2 : 0 });

const isOpen = (r) => ["todo", "doing", "waiting"].includes(r.status);
const isLate = (r) => isOpen(r) && r.due && daysUntil(r.due) < 0;
const STATUS = () => BOOT.options.status;
function statusLabel(r) {
  if (r.status === "waiting") return r.created_by_name ? `Aguardando ${firstName(r.created_by_name)}` : "Aguardando retorno";
  return STATUS()[r.status];
}
const statusBadge = (r) => `<span class="status ${r.status}">${esc(statusLabel(r))}</span>`;
function dueBadge(r) {
  if (!r.due) return "";
  const full = fmtDate(r.due);
  if (!isOpen(r)) return `<span class="due faint" title="Prazo: ${esc(full)}">${icon("cal")}${esc(full)}</span>`;
  const d = daysUntil(r.due);
  let txt, cls = "";
  if (d < 0) { txt = d === -1 ? "1 dia atrasado" : `${-d} dias atrasado`; cls = "late"; }
  else if (d === 0) { txt = "Hoje"; cls = "soon"; }
  else if (d === 1) { txt = "Amanhã"; cls = "soon"; }
  else if (d < 7) txt = fmtDate(r.due, { weekday: "short" });
  else txt = full;
  return `<span class="due ${cls}" title="Prazo: ${esc(full)}">${icon("cal")}${esc(txt)}</span>`;
}
const prio = (p) => p && p !== "Baixa" ? `<span class="prio ${esc(p)}" title="Prioridade ${esc(p.toLowerCase())}">${esc(p)}</span>` : "";

function safeUrl(u) {
  return /^https?:\/\//i.test(u || "") ? u : "";
}
function igUrl(h) {
  if (!h) return "";
  if (/^https?:\/\//i.test(h)) return h;
  const m = h.replace(/^@/, "").match(/^[A-Za-z0-9._]+$/);
  return m ? `https://instagram.com/${m[0]}` : "";
}
// wa.me wants the international number, digits only. People type Brazilian numbers as
// they dial them: "0 32 99999-9999" (the trunk zero), "(11) 98888-7777", "+55 11 ...",
// "0055 ..."; a number with the trunk zero passed as "wa.me/032..." and WhatsApp refused it.
// The link is one whole number (11 to 15 digits, not starting with zero) or none at all: a
// field with two numbers ("... / ...") gives the first whole one, where both run together
// were a 22-digit link.
function waUrl(n) {
  for (const raw of String(n || "").split(/[^\d\s().+-]+/)) {
    let d = raw.replace(/\D/g, "");
    const intl = raw.trim().startsWith("+") || /^00/.test(d);  // typed as international: no 55 added
    d = d.replace(/^00/, "");  // the international prefix
    if (/^0\d{10,11}$/.test(d)) d = d.slice(1);  // the trunk zero before the area code
    if (!intl && /^\d{10,11}$/.test(d)) d = "55" + d;  // a whole national number, area code and all
    if (/^[1-9]\d{10,14}$/.test(d)) return `https://wa.me/${d}`;
  }
  return "";
}

function sortOpen(a, b) {
  const da = a.due || "9999", db = b.due || "9999";
  if (da !== db) return da < db ? -1 : 1;
  const p = { Alta: 0, "Média": 1, Baixa: 2 };
  return (p[a.priority] ?? 1) - (p[b.priority] ?? 1) || a.id - b.id;
}

const spinner = () => `<div class="loading"><div class="spinner"></div></div>`;

// ---------- request card (board, dashboard, client page) --------------------------------

function rcard(r, { client = true, drag = false } = {}) {
  const quick = drag && r.status === "waiting" ? `<button type="button" class="qact" data-qact="${r.id}" data-to="todo" title="Voltar para A fazer">Retomar</button>`
    : drag && (r.status === "todo" || r.status === "doing") ? `<button type="button" class="qact" data-qact="${r.id}" data-to="done" title="Marcar como Concluído">Concluir</button>` : "";
  return `<a class="rcard" href="#/pedido/${r.id}" data-id="${r.id}" ${drag ? 'draggable="true"' : ""}>
    <div class="top">${client ? `${avatar(r.client_name)}<span class="cname">${esc(r.client_name)}</span>` : `<span class="tag">${esc(r.kind || "Pedido")}</span>`}<span class="num">#${r.id}</span></div>
    ${client && r.kind ? `<div class="row-gap" style="margin-bottom:6px"><span class="tag">${esc(r.kind)}</span></div>` : ""}
    <div class="what">${esc(r.what)}</div>
    ${r.status === "waiting" && r.missing ? `<div class="missing">${esc(r.missing)}</div>` : ""}
    <div class="meta">${dueBadge(r)}${prio(r.priority)}${r.budget != null ? `<span title="Verba">${esc(money(r.budget))}</span>` : ""}
      ${r.comments ? `<span title="${r.comments} ${r.comments === 1 ? "comentário" : "comentários"}">${icon("msg")} ${r.comments}</span>` : ""}
      ${!client ? statusBadge(r) : ""}${quick}</div>
  </a>`;
}

// ---------- shell: nav, tab bar, account menu --------------------------------------------

const NAV = [
  ["#/", "dash", "Painel"],
  ["#/quadro", "board", "Quadro"],
  ["#/pedidos", "list", "Pedidos"],
  ["#/clientes", "clients", "Clientes"],
  ["#/configuracoes", "gear", "Configurações"],
];

const FIN_NAV = ["#/financeiro", "money", "Financeiro"];
const finVisible = () => Boolean(BOOT?.finance?.visible);
// Campanhas (decision 8) sits after Pedidos; members see it too (the clients' numbers the
// team already sees), admins get the extra buttons
const CAMP_NAV = ["#/campanhas", "chart", "Campanhas"];
const metaVisible = () => Boolean(BOOT?.meta?.enabled);

// The screen the person chose to open the Pauta on (Perfil, "Tela inicial"); none is the
// Painel. One they can't see any more (Campanhas with Meta off, Financeiro hidden) counts
// as none. It only decides where the app opens without an address of its own (the icon,
// the bare domain): a link to a request still opens the request.
const STARTS = { quadro: "Quadro", pedidos: "Pedidos", clientes: "Clientes", campanhas: "Campanhas", financeiro: "Financeiro" };
const startVisible = (s) => (s === "campanhas" ? metaVisible() : s === "financeiro" ? finVisible() : s in STARTS);
const startScreen = () => (ME.start && startVisible(ME.start) ? ME.start : "");
// The Painel's own address. "#/" would be the chosen screen again on the next reload, so
// with one chosen the menu's Painel goes to "#/painel", which always is the Painel.
const homeHash = () => (startScreen() ? "#/painel" : "#/");
// The logo is "home": the chosen screen, for whoever chose one (the Painel stays in the menu).
const logoHash = () => (startScreen() ? `#/${startScreen()}` : "#/");

// A release shows as "v1.13.0". A branch build on acceptance is "1.13.1.dev41+g41acf5dab1f0"
// (deploy-branch.yml), too long for the badge: it shows the start of the commit instead, and
// the whole version stays in the tooltip and at the foot of Equipe.
function shortVersion(version) {
  const commit = /\+g([0-9a-f]{7})/.exec(version);
  return commit ? commit[1] : `v${version}`;
}

function renderShell() {
  const open = REQS ? REQS.filter(isOpen).length : null;
  // Financeiro sits after Clientes; on the phone it takes Quadro's slot (decision 7), and
  // Campanhas takes that slot over both when Meta is on (Quadro stays a tap from the Painel)
  // Publicações (beta, docs/publishing-spec.md) after those, where the Instagram app is set
  const home = [homeHash(), "dash", "Painel"];
  const nav = NAV.flatMap((e) => (e[0] === "#/configuracoes" && finVisible() ? [FIN_NAV, e]
    : e[0] === "#/pedidos" ? [e, ...(metaVisible() ? [CAMP_NAV] : []), ...(pubVisible() ? [PUB_NAV] : [])]
    : e[0] === "#/" ? [home] : [e]));
  $("#nav").innerHTML = `<a href="#/novo" class="btn primary newbtn">${icon("plus")}Novo pedido</a>` +
    nav.map(([h, i, t]) => `<a href="${h}" data-nav="${h}">${icon(i)}${t}${h === "#/pedidos" && open ? `<span class="count">${open}</span>` : ""}</a>`).join("");
  $("#tabbar").innerHTML = [
    home, ["#/pedidos", "list", "Pedidos"], ["#/novo", "plus", "Novo"],
    metaVisible() ? CAMP_NAV : finVisible() ? FIN_NAV : ["#/quadro", "board", "Quadro"], ["#/clientes", "clients", "Clientes"],
  ].map(([h, i, t]) => `<a href="${h}" data-nav="${h}">${icon(i)}${t}</a>`).join("");
  $("#sidefoot").innerHTML = `<button class="me-chip" id="mechip">${avatar(ME.name, "md round", ME.avatar)}<div><b>${esc(ME.name)}</b><span>${ME.is_admin ? "Administrador" : "Membro"}</span></div></button>`;
  const top = $("#topnew");
  top.outerHTML = `<a href="#/perfil" id="topnew" aria-label="Seu perfil">${avatar(ME.name, "md round", ME.avatar)}</a>`;
  const tm = $("#topmenu");
  if (tm) {
    tm.innerHTML = icon("menu");
    tm.onclick = (e) => { e.stopPropagation(); toggleMenu(true); };
  }
  $("#mechip").addEventListener("click", (e) => { e.stopPropagation(); toggleMenu(false); });
  // the live release, small, next to the name (sidebar and phone top bar)
  $$(".brand").forEach((b) => {
    b.setAttribute("href", logoHash());
    b.querySelector(".ver")?.remove();
    if (BOOT?.version) b.insertAdjacentHTML("beforeend", `<span class="ver" title="Versão ${esc(BOOT.version)}">${esc(shortVersion(BOOT.version))}</span>`);
  });
  markNav();
}

function markNav() {
  const h = location.hash || "#/";
  const base = "#/" + (h.slice(2).split(/[/?]/)[0] || "");
  const map = { "#/pedido": "#/pedidos", "#/cliente": "#/clientes", "#/campanha": "#/campanhas", "#/": homeHash(), "#/painel": homeHash() };
  const want = map[base] || base;
  $$("[data-nav]").forEach((a) => a.classList.toggle("on", a.dataset.nav === want));
}

function toggleMenu(mobile = false) {
  const old = $(".menu");
  const tm = $("#topmenu");
  if (old) { old.remove(); tm?.setAttribute("aria-expanded", "false"); return; }
  const m = document.createElement("div");
  m.className = "menu" + (mobile ? " topmenu" : "");
  const extra = mobile ? [
    ["#/quadro", "board", "Quadro"],
    ...(finVisible() ? [FIN_NAV] : []),
    ...(pubVisible() ? [PUB_NAV] : []),
  ].map(([h, i, t]) => `<a href="${h}">${icon(i)}${t}</a>`).join("") : "";
  m.innerHTML = `${extra}${extra ? '<div class="menu-sep"></div>' : ""}<a href="#/perfil">${icon("user")}Meu perfil</a>
    <a href="#/configuracoes">${icon("gear")}Configurações</a>
    ${ME.auth ? `<button data-act="logout">${icon("logout")}Sair</button>` : ""}`;
  (mobile ? $(".topbar") : $(".side")).appendChild(m);
  if (mobile) tm?.setAttribute("aria-expanded", "true");
  const close = () => { m.remove(); tm?.setAttribute("aria-expanded", "false"); };
  m.addEventListener("click", (e) => {
    if (e.target.closest("[data-act]")?.dataset.act === "logout") logout();
    close();
  });
  setTimeout(() => document.addEventListener("click", close, { once: true }));
}
