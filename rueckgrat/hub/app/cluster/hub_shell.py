from __future__ import annotations

import html
import json

from .web_i18n import COOKIE_NAME, WebI18n


class HubShell:
    # #331 HTTP security headers applied to Hub Management pages and API responses
    SECURITY_HEADERS = {
        "X-Content-Type-Options": "nosniff",
        "X-Frame-Options": "DENY",
        "Referrer-Policy": "no-referrer",
        "Content-Security-Policy": (
            "default-src 'self'; "
            "script-src 'self' 'unsafe-inline'; "
            "style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data: blob:; "
            "connect-src 'self' ws: wss:; "
            "font-src 'self' data:; "
            "frame-ancestors 'none'; "
            "base-uri 'self'; "
            "form-action 'self'"
        ),
    }
    """Shared dark-themed shell for the Hub Management sub-sites (Dashboard, Cluster, Logs, Users, Debug).

    Owns the common CSS, the header with the sub-site navigation, the sign-in box and the
    shared auth script (the JWT lives in sessionStorage, so it is kept when switching sub-sites).
    A sub-site page supplies its own content, extra CSS and script; the script registers
    `window.onHubLogin` which the shell calls once a token is available.
    """

    SUBSITES = (
        ("dashboard", "/dashboard", "Dashboard"),
        ("cluster", "/cluster", "Cluster"),
        ("users", "/users", "Users"),
        ("analytics", "/analytics", "Analytics"),
        ("logs", "/logs", "Logs"),
        ("protocols", "/protocols", "Protocols"),
        ("debug", "/debug", "Debug"),
    )

    _CSS = r"""  :root {
    --bg: #0f1115;
    --panel: #171a21;
    --panel-alt: #12151b;
    --border: #262b36;
    --text: #e6e9ef;
    --muted: #8b93a6;
    --accent: #3b82f6;
    --accent-hover: #2563eb;
    --ok: #22c55e;
    --warn: #f59e0b;
    --err: #ef4444;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0;
    font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif;
    background: var(--bg);
    color: var(--text);
    line-height: 1.45;
  }
  header {
    display: flex;
    justify-content: space-between;
    align-items: center;
    padding: 1rem 1.5rem;
    border-bottom: 1px solid var(--border);
    background: var(--panel);
  }
  header h1 { margin: 0; font-size: 1.15rem; font-weight: 600; }
  .brand-logo { height: 1.25em; width: auto; vertical-align: -0.22em; }
  main { max-width: 1440px; margin: 1.5rem auto; padding: 0 1.25rem 3rem; }
  section {
    background: var(--panel);
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 1.25rem;
    margin-bottom: 1.25rem;
  }
  h2 { margin: 0 0 .9rem; font-size: 1rem; font-weight: 600; }
  .muted { color: var(--muted); font-size: .88rem; }
  a, a:visited { color: #60a5fa; text-decoration: none; }
  a:hover { text-decoration: underline; }
  .row { display: flex; gap: .75rem; flex-wrap: wrap; align-items: center; }
  .grid { display: grid; gap: .75rem; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); }
  label.field { display: flex; flex-direction: column; gap: .3rem; font-size: .82rem; color: var(--muted); }
  input, select, button {
    font: inherit;
    font-size: .9rem;
    padding: .5rem .7rem;
    border-radius: 7px;
    border: 1px solid var(--border);
    background: var(--panel-alt);
    color: var(--text);
  }
  input:focus, select:focus { outline: none; border-color: var(--accent); }
  button {
    background: var(--accent);
    border-color: var(--accent);
    color: #fff;
    cursor: pointer;
    font-weight: 500;
  }
  button:hover { background: var(--accent-hover); }
  button.secondary { background: transparent; border-color: var(--border); color: var(--text); }
  button.secondary:hover { background: #202531; }
  button.danger { background: transparent; border-color: #5c2329; color: #f87171; }
  button.danger:hover { background: #3b171b; }
  button.copy-log-btn { padding: .1rem .45rem; font-size: .76rem; margin-left: .5rem; vertical-align: middle; }
  .dbg-text-wrap { position: relative; }
  .dbg-text-wrap > button.copy-log-btn { float: right; margin: 0 0 .15rem .5rem; }
  .status-dot {
    display: inline-block;
    width: 8px;
    height: 8px;
    border-radius: 50%;
    margin-right: .4rem;
  }
  .dot-ok { background: var(--ok); }
  .dot-off { background: var(--muted); }
  .dot-offline { background: var(--err); }
  .txt-ok { color: var(--ok); }
  .txt-err { color: var(--err); }
  .node-card {
    background: var(--panel-alt);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 1rem;
    margin-bottom: .9rem;
  }
  .node-card:last-child { margin-bottom: 0; }
  .node-head {
    display: flex;
    justify-content: space-between;
    align-items: baseline;
    gap: .75rem;
    flex-wrap: wrap;
    margin-bottom: .6rem;
  }
  .meta-line { font-size: .85rem; color: var(--muted); margin-bottom: .75rem; }
  .role-desc { color: var(--muted); font-size: .84rem; }
  pre.compose {
    background: #0a0c10;
    border: 1px solid var(--border);
    border-radius: 6px;
    padding: .75rem;
    overflow: auto;
    max-height: 360px;
    font-size: .8rem;
    margin-top: .75rem;
  }
  .peer-row {
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: .75rem;
    flex-wrap: wrap;
    padding: .7rem .85rem;
    background: var(--panel-alt);
    border: 1px solid var(--border);
    border-radius: 8px;
    margin-bottom: .6rem;
  }
  .msg { font-size: .88rem; margin-top: .6rem; }
  .msg.err { color: var(--err); }
  .msg.ok { color: var(--ok); }
  .hidden { display: none !important; }
  #loginBox { max-width: 380px; margin: 4rem auto; }
  .tabs { display: flex; gap: .4rem; margin-bottom: 1.25rem; border-bottom: 1px solid var(--border); }
  .tabs button {
    background: transparent;
    border: none;
    border-bottom: 2px solid transparent;
    border-radius: 0;
    color: var(--muted);
    padding: .55rem .9rem;
  }
  .tabs button:hover { background: transparent; color: var(--text); }
  .tabs button.active { color: var(--text); border-bottom-color: var(--accent); }
  details { margin-top: .75rem; }
  .deploy-strip { margin: -.25rem 0 .75rem; font-size: .85rem; }
  .deploy-head { display: flex; align-items: baseline; gap: .5rem; flex-wrap: wrap; }
  .deploy-phase { font-weight: 600; }
  .deploy-strip.failed .deploy-phase { color: var(--err); }
  .deploy-strip.canceled .deploy-phase, .deploy-strip.canceling .deploy-phase { color: var(--warn); }
  .deploy-cancel-btn { margin-left: auto; padding: .2rem .55rem; font-size: .78rem; }
  .deploy-bar {
    position: relative;
    height: 4px;
    margin-top: .35rem;
    background: var(--border);
    border-radius: 2px;
    overflow: hidden;
  }
  .deploy-bar > span {
    position: absolute;
    top: 0;
    bottom: 0;
    width: 35%;
    border-radius: 2px;
    background: var(--accent);
    animation: deploy-slide 1.4s ease-in-out infinite;
  }
  .deploy-bar.determinate > span {
    left: 0;
    width: 0;
    animation: none;
    transition: width .4s ease;
  }
  .deploy-strip.failed .deploy-bar > span { animation: none; width: 100%; background: var(--err); }
  .deploy-strip.canceled .deploy-bar > span { animation: none; left: 0; width: 100%; background: var(--warn); }
  .deploy-strip.canceling .deploy-bar > span { background: var(--warn); }
  @keyframes deploy-slide {
    0% { left: -35%; }
    100% { left: 100%; }
  }
  .deploy-strip details { margin-top: .35rem; }
  pre.deploy-log {
    background: #0a0c10;
    border: 1px solid var(--border);
    border-radius: 6px;
    padding: .5rem .6rem;
    margin: .35rem 0 0;
    max-height: 220px;
    overflow: auto;
    font-size: .76rem;
    white-space: pre-wrap;
    word-break: break-word;
  }
  summary { cursor: pointer; color: var(--muted); font-size: .88rem; }
  .setup-intro { margin: -.4rem 0 .8rem; }
  .setup-tree { display: flex; flex-direction: column; }
  .tree-branch { border-top: 1px solid var(--border); }
  .tree-branch:first-child { border-top: none; }
  .tree-parent {
    display: grid;
    grid-template-columns: 20px auto minmax(150px, 1fr) auto;
    align-items: center;
    gap: .6rem;
    padding: .55rem .4rem;
    border-radius: 6px;
  }
  .tree-parent:hover { background: #1a1f29; }
  .tree-toggle {
    background: transparent;
    border: none;
    color: var(--muted);
    padding: 0;
    width: 20px;
    font-size: .8rem;
    line-height: 1;
    cursor: pointer;
  }
  .tree-toggle:hover { background: transparent; color: var(--text); }
  .tree-parent input[type="checkbox"], .tree-child input[type="checkbox"] {
    width: 16px;
    height: 16px;
    margin: 0;
    cursor: pointer;
    accent-color: var(--accent);
  }
  .tree-title { display: flex; align-items: baseline; gap: .7rem; flex-wrap: wrap; min-width: 0; cursor: pointer; }
  .tree-summary { color: var(--muted); font-size: .82rem; text-align: right; white-space: nowrap; }
  .tree-children {
    margin: 0 0 .45rem 36px;
    padding-left: 0;
  }
  .tree-children.collapsed { display: none; }
  .tree-child {
    position: relative;
    display: grid;
    grid-template-columns: 16px minmax(150px, 200px) minmax(0, 1fr) minmax(245px, 300px);
    grid-template-areas:
      "check name hint node"
      ". desc desc desc"
      ". models models models";
    grid-template-columns: 16px minmax(150px, 200px) minmax(0, 1fr) minmax(245px, 300px);
    /* checkbox, name, resource hint and node select share the first row and are vertically centred on it */
    align-items: center;
    column-gap: .65rem;
    row-gap: .15rem;
    padding: .38rem .4rem .38rem 1.5rem;
    margin-left: 0;
  }
  .service-adv-toggle-wrap { margin-top: .25rem; }
  .service-adv-toggle { font-size: .8rem; padding: .25rem .6rem; }
  .service-adv {
    margin: .2rem 0 .5rem 1.5rem;
    padding: .55rem .75rem .7rem;
    border: 1px solid var(--border);
    border-radius: 8px;
    background: var(--panel-alt);
  }
  .service-adv.hidden { display: none; }
  .service-models {
    grid-area: models;
    display: flex;
    flex-wrap: wrap;
    gap: .5rem .85rem;
    align-items: center;
    margin-top: .25rem;
  }
  .model-field {
    display: inline-flex;
    align-items: center;
    gap: .4rem;
    font-size: .8rem;
    color: var(--muted);
    max-width: 100%;
  }
  .model-field select.model-select {
    font-size: .82rem;
    padding: .28rem .45rem;
    max-width: 340px;
  }
  .adv-group {
    margin-top: .9rem;
    padding: .65rem .85rem;
    background: var(--panel-alt);
    border: 1px solid var(--border);
    border-radius: 8px;
  }
  .adv-group > summary {
    font-weight: 600;
    color: var(--text);
  }
  .adv-grid {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(175px, 1fr));
    gap: .6rem;
    margin-top: .65rem;
  }
  .adv-grid > .field-wide {
    grid-column: 1 / -1;
  }
  .adv-grid > .field-wide input {
    width: 100%;
    box-sizing: border-box;
  }
  .node-adv-section {
    margin-top: .75rem;
    padding-top: .65rem;
    border-top: 1px solid var(--border);
  }
  .node-adv-title {
    font-size: .8rem;
    font-weight: 600;
    color: var(--muted);
    text-transform: uppercase;
    letter-spacing: .04em;
    margin-bottom: .45rem;
  }
  /* the trunk lives on .tree-item (the role row plus its Advanced panel), so it stays continuous when
     Advanced is open; the elbow lives on .tree-child, centred on the first grid row */
  .tree-item {
    position: relative;
    /* keep the bottom margin of an open Advanced panel inside the item, so the trunk reaches the next row */
    display: flow-root;
  }
  .tree-item::before {
    content: "";
    position: absolute;
    left: 0;
    top: 0;
    bottom: 0;
    border-left: 1px solid var(--border);
    /* above the row's hover background, which the positioned .tree-child would otherwise paint over it */
    z-index: 1;
  }
  .tree-item:last-child::before {
    bottom: auto;
    /* down to the elbow: row padding + half the first grid row (at least the node select) */
    height: calc(.38rem + 18px);
  }
  /* the elbow lives on .tree-child and spans its first grid row, so it stays centred on the checkbox,
     name, resource hint and node select even when the service name wraps */
  .tree-child::after {
    content: "";
    position: absolute;
    grid-column: 1;
    grid-row: 1;
    align-self: center;
    left: 0;
    width: 1rem;
    border-top: 1px solid var(--border);
  }
  .tree-child:hover { background: #161a22; }
  .tree-child > input[type="checkbox"] { grid-area: check; }
  .tree-child > .service-name { grid-area: name; }
  .tree-child > .resource-hint { grid-area: hint; }
  .tree-child > select.node-select { grid-area: node; width: 100%; min-width: 245px; }
  .tree-child select:disabled { opacity: .45; }
  .service-name { font-size: .9rem; cursor: pointer; }
  .service-desc {
    grid-area: desc;
    color: var(--muted);
    font-size: .78rem;
    line-height: 1.3;
    min-width: 0;
  }
  .resource-hint { color: var(--muted); font-size: .8rem; white-space: nowrap; text-align: right; }
  .feature-name { font-weight: 500; cursor: pointer; }
  @media (max-width: 760px) {
    .tree-child {
      grid-template-columns: 16px 1fr;
      grid-template-areas:
        "check name"
        ". desc"
        ". hint"
        ". node";
    }
    .resource-hint { text-align: left; }
    .tree-parent { grid-template-columns: 20px auto 1fr; }
    .tree-summary { grid-column: 3; text-align: left; }
  }
  .role-pills { display: flex; flex-wrap: wrap; gap: .35rem; margin: .2rem 0 .8rem; }
  .role-dot {
    display: inline-block;
    width: 8px;
    height: 8px;
    border-radius: 50%;
    margin-right: .4rem;
    flex-shrink: 0;
    vertical-align: middle;
  }
  .pill {
    display: inline-flex;
    align-items: center;
    font-size: .78rem;
    padding: .12rem .55rem;
    border-radius: 999px;
    border: 1px solid var(--border);
    background: #1a1f29;
    color: var(--text);
  }
  .pill.pending { border-style: dashed; border-color: var(--accent); }
  .pill.ok { color: var(--ok); border-color: #1f5a36; }
  .pill.err { color: var(--err); border-color: #5c2329; }
  .pill.warn { color: var(--warn); border-color: #6b4f12; }
  .node-head .pill + .pill { margin-left: .3rem; }
  .usage { display: flex; flex-direction: column; gap: .35rem; margin-bottom: .4rem; }
  .usage-row {
    display: grid;
    grid-template-columns: 46px 1fr 130px;
    align-items: center;
    gap: .6rem;
    font-size: .82rem;
  }
  .usage-label { color: var(--muted); }
  .usage-track {
    display: flex;
    gap: 1px;
    height: 10px;
    border-radius: 999px;
    background: #0a0c10;
    border: 1px solid var(--border);
    overflow: hidden;
  }
  .usage-track.over { border-color: var(--err); }
  .usage-seg { height: 100%; min-width: 2px; transition: width .2s ease; }
  .usage-value { text-align: right; color: var(--muted); font-variant-numeric: tabular-nums; }
  .usage-value.over { color: var(--err); font-weight: 500; }
  .dot-warn { background: var(--warn); }
  .dot-err { background: var(--err); }
  header { gap: 1rem; flex-wrap: wrap; }
  .brand { display: flex; align-items: center; gap: 1.5rem; flex-wrap: wrap; }
  .site-nav { display: flex; gap: .25rem; }
  .site-nav a {
    color: var(--muted);
    text-decoration: none;
    font-size: .9rem;
    font-weight: 500;
    padding: .35rem .75rem;
    border-radius: 7px;
  }
  .site-nav a:hover { color: var(--text); background: #202531; }
  .site-nav a.active { color: var(--text); background: #1d2636; box-shadow: inset 0 -2px 0 var(--accent); }
  .header-actions { display: flex; align-items: center; gap: .6rem; }
  .lang-select { padding: .35rem .55rem; font-size: .85rem; }"""

    _LOGIN = r"""  <section id="loginBox" class="hidden">
    <h2 id="loginTitle">{{i18n:auth.sign_in_title}}</h2>
    <p id="loginSubtitle" class="muted">{{i18n:auth.sign_in_subtitle}}</p>
    <form id="loginForm" class="grid" style="grid-template-columns:1fr">
      <label class="field">{{i18n:auth.username}}
        <input id="loginUser" autocomplete="username" required>
      </label>
      <label class="field">{{i18n:auth.password}}
        <input id="loginPass" type="password" autocomplete="current-password" required>
      </label>
      <div class="row">
        <button id="loginSubmitBtn" type="submit">{{i18n:auth.sign_in}}</button>
        <button id="signupBtn" type="button" class="secondary hidden">{{i18n:auth.create_account}}</button>
        <button id="setupAdminBtn" type="button" class="hidden">{{i18n:auth.create_admin_account}}</button>
      </div>
    </form>
    <div id="loginMsg" class="msg"></div>
  </section>
"""

    _AUTH_SCRIPT = r"""const TOKEN_KEY = "rg_cluster_jwt";

function getToken() { return sessionStorage.getItem(TOKEN_KEY) || ""; }
function setToken(t) { if (t) sessionStorage.setItem(TOKEN_KEY, t); else sessionStorage.removeItem(TOKEN_KEY); }

async function apiFetch(url, opts) {
  opts = opts || {};
  const headers = Object.assign({ "Accept": "application/json" }, opts.headers || {});
  const token = getToken();
  if (token) headers["Authorization"] = "Bearer " + token;
  if (opts.body && !headers["Content-Type"]) headers["Content-Type"] = "application/json";
  const res = await fetch(url, Object.assign({}, opts, { headers: headers }));
  const text = await res.text();
  let data = {};
  try { data = text ? JSON.parse(text) : {}; } catch (_) {}
  if (res.status === 401) {
    setToken("");
    showLogin();
    throw new Error("Unauthorized");
  }
  // #326 signed in, but not a Hub Management admin: back to the sign-in with a clear message
  if (res.status === 403 && data.detail === "Admin access required") {
    setToken("");
    showLogin();
    const msg = document.getElementById("loginMsg");
    msg.className = "msg err";
    msg.textContent = tr("auth.admin_required");
    throw new Error("Unauthorized");
  }
  if (!res.ok) throw new Error(data.detail || data.error || ("HTTP " + res.status));
  return data;
}

function showLogin() {
  document.getElementById("loginBox").classList.remove("hidden");
  document.getElementById("appContent").classList.add("hidden");
  document.getElementById("logoutBtn").classList.add("hidden");
  document.getElementById("siteNav").classList.add("hidden");
  fetch("/api/cluster/setup-status").then(r => r.json()).then(showLoginMode).catch(() => {
    fetch("/signup-mode").then(r => r.json()).then(d => showLoginMode({ needs_admin: false, signup_mode: d.mode })).catch(() => {});
  });
}

// no users yet: ask for the admin account. otherwise sign in, plus "Create account" only when signup is open.
let adminSetupNeeded = false;
function showLoginMode(status) {
  adminSetupNeeded = Boolean(status.needs_admin);
  document.getElementById("loginTitle").textContent = adminSetupNeeded ? tr("auth.setup_admin_title") : tr("auth.sign_in_title");
  document.getElementById("loginSubtitle").textContent = adminSetupNeeded
    ? tr("auth.setup_admin_subtitle")
    : tr("auth.sign_in_subtitle");
  document.getElementById("loginSubmitBtn").classList.toggle("hidden", adminSetupNeeded);
  document.getElementById("setupAdminBtn").classList.toggle("hidden", !adminSetupNeeded);
  document.getElementById("signupBtn").classList.toggle("hidden", adminSetupNeeded || status.signup_mode !== "open");
  document.getElementById("loginPass").autocomplete = adminSetupNeeded ? "new-password" : "current-password";
}

function showApp() {
  document.getElementById("loginBox").classList.add("hidden");
  document.getElementById("appContent").classList.remove("hidden");
  document.getElementById("logoutBtn").classList.remove("hidden");
  document.getElementById("siteNav").classList.remove("hidden");
}

function escapeHtml(s) {
  return String(s || "").replace(/[&<>"']/g, ch => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", "\"": "&quot;", "'": "&#39;" }[ch]));
}

const ROLE_COLORS = {
  hub: "#64748b",
  llama: "#3b82f6",
  instruct_llama: "#8b5cf6",
  embedding: "#14b8a6",
  decision: "#06b6d4",
  image_gen: "#ec4899",
  tts: "#f59e0b",
  stt: "#22c55e",
  cameras: "#f97316",
};

function roleColor(role) { return ROLE_COLORS[role] || "#3b82f6"; }

document.getElementById("loginForm").addEventListener("submit", async e => {
  e.preventDefault();
  if (adminSetupNeeded) { document.getElementById("setupAdminBtn").click(); return; }
  const msg = document.getElementById("loginMsg");
  msg.className = "msg";
  msg.textContent = tr("auth.signing_in");
  try {
    const res = await fetch("/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        user_name: document.getElementById("loginUser").value.trim(),
        user_passwd: document.getElementById("loginPass").value,
      }),
    });
    if (!res.ok) throw new Error(tr("auth.invalid_credentials"));
    const data = await res.json();
    setToken(data.access_token);
    msg.textContent = "";
    window.onHubLogin();
  } catch (err) {
    msg.className = "msg err";
    msg.textContent = err.message;
  }
});

document.getElementById("signupBtn").addEventListener("click", async () => {
  const msg = document.getElementById("loginMsg");
  msg.className = "msg";
  const user_name = document.getElementById("loginUser").value.trim();
  const user_passwd = document.getElementById("loginPass").value;
  if (!user_name || !user_passwd) { msg.className = "msg err"; msg.textContent = tr("auth.enter_credentials"); return; }
  try {
    const res = await fetch("/users", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ user_name: user_name, user_passwd: user_passwd }),
    });
    if (!res.ok) {
      const d = await res.json().catch(() => ({}));
      throw new Error(d.detail || tr("auth.signup_failed"));
    }
    msg.className = "msg ok";
    msg.textContent = tr("auth.account_created");
  } catch (err) {
    msg.className = "msg err";
    msg.textContent = err.message;
  }
});

document.getElementById("setupAdminBtn").addEventListener("click", async () => {
  const msg = document.getElementById("loginMsg");
  msg.className = "msg";
  const user_name = document.getElementById("loginUser").value.trim();
  const user_passwd = document.getElementById("loginPass").value;
  if (!user_name || !user_passwd) { msg.className = "msg err"; msg.textContent = tr("auth.enter_credentials"); return; }
  msg.textContent = tr("auth.creating_admin");
  try {
    const res = await fetch("/api/cluster/setup-admin", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ username: user_name, password: user_passwd }),
    });
    if (!res.ok) {
      const d = await res.json().catch(() => ({}));
      if (res.status === 409) showLogin();
      throw new Error(d.detail || tr("auth.create_admin_failed"));
    }
    const login = await fetch("/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ user_name: user_name, user_passwd: user_passwd }),
    });
    if (!login.ok) throw new Error("Admin account created. Please sign in.");
    setToken((await login.json()).access_token);
    document.getElementById("loginPass").value = "";
    msg.textContent = "";
    window.onHubLogin();
  } catch (err) {
    msg.className = "msg err";
    msg.textContent = err.message;
  }
});

document.getElementById("logoutBtn").addEventListener("click", () => { setToken(""); showLogin(); });
const _langSel = document.getElementById("langSelect");
if (_langSel) {
  _langSel.addEventListener("change", () => {
    document.cookie = "rg_lang=" + encodeURIComponent(_langSel.value) + "; path=/; max-age=31536000; SameSite=Lax";
    window.location.reload();
  });
}

// Copy buttons for log views: navigator.clipboard needs a secure context, plain http on the LAN falls back to execCommand
async function copyToClipboard(text) {
  if (navigator.clipboard && window.isSecureContext) {
    try { await navigator.clipboard.writeText(text); return true; } catch (_) {}
  }
  const ta = document.createElement("textarea");
  ta.value = text;
  ta.setAttribute("readonly", "");
  ta.style.position = "fixed";
  ta.style.opacity = "0";
  document.body.appendChild(ta);
  ta.select();
  let ok = false;
  try { ok = document.execCommand("copy"); } catch (_) {}
  ta.remove();
  return ok;
}

// data-copy-log names the id of the element to copy, or is empty to copy the <pre> next to / inside the button's container
document.addEventListener("click", async e => {
  const btn = e.target.closest("button[data-copy-log]");
  if (!btn) return;
  e.preventDefault();
  e.stopPropagation();
  const id = btn.getAttribute("data-copy-log");
  const box = btn.closest("details") || btn.parentElement;
  const target = id ? document.getElementById(id) : (box && box.querySelector("pre"));
  const ok = target ? await copyToClipboard(target.textContent) : false;
  if (!btn.dataset.copyLabel) btn.dataset.copyLabel = btn.textContent;
  btn.textContent = ok ? tr("common.copied") : "Copy failed";
  clearTimeout(btn._copyTimer);
  btn._copyTimer = setTimeout(() => { btn.textContent = btn.dataset.copyLabel; }, 1200);
}, true);

// true while the user has text selected inside el, so a refresh does not wipe the selection
function hasSelectionInside(el) {
  const sel = window.getSelection();
  if (!sel || sel.isCollapsed || !sel.rangeCount || !el) return false;
  const node = sel.getRangeAt(0).commonAncestorContainer;
  return el.contains(node.nodeType === 1 ? node : node.parentNode);
}

// deploy log <details>: open while a deploy runs or failed, collapsed once Synced, unless the user toggled it for that status
const deployLogOverrides = new Map();
function deployLogIsOpen(nodeId, synced) {
  const o = deployLogOverrides.get(nodeId);
  return (o && o.synced === synced) ? o.open : !synced;
}
function trackDeployLogToggles(containerId) {
  const el = document.getElementById(containerId);
  if (!el) return;
  el.addEventListener("toggle", e => {
    const d = e.target;
    if (d instanceof HTMLDetailsElement && d.hasAttribute("data-deploy-log") && d.isConnected) {
      deployLogOverrides.set(d.getAttribute("data-deploy-log"), { open: d.open, synced: d.getAttribute("data-deploy-synced") === "1" });
    }
  }, true);
}
"""

    def render(
        self,
        active: str,
        title: str,
        cluster_name: str = "",
        content: str = "",
        styles: str = "",
        script: str = "",
        lang: str = "en",
        title_key: str | None = None,
    ) -> str:
        i18n = WebI18n(lang)
        active_lang = i18n.get_language()
        safe_name = html.escape(cluster_name or "")
        title_suffix = f" ({safe_name})" if safe_name else ""
        header_cluster = f"&middot; {safe_name}" if safe_name else ""
        page_title = i18n.translate(title_key) if title_key else title
        nav = "\n".join(
            '    <a href="' + href + '"' + (' class="active" aria-current="page"' if key == active else "") + ">"
            + html.escape(i18n.translate("nav." + key)) + "</a>"
            for key, href, _label in self.SUBSITES
        )
        lang_options = "\n".join(
            '      <option value="' + code + '"' + (" selected" if code == active_lang else "") + ">"
            + html.escape(native) + "</option>"
            for code, native in WebI18n.supported_languages()
        )
        i18n_script = (
            "const RG_LANG = " + json.dumps(active_lang) + ";\n"
            "const RG_I18N = " + i18n.to_js_json() + ";\n"
            "function tr(key, vars) {\n"
            "  let s = (RG_I18N && Object.prototype.hasOwnProperty.call(RG_I18N, key)) ? RG_I18N[key] : key;\n"
            "  if (vars) {\n"
            "    for (const k of Object.keys(vars)) {\n"
            '      s = s.replaceAll("{" + k + "}", String(vars[k]));\n'
            "    }\n"
            "  }\n"
            "  return s;\n"
            "}\n"
        )
        return (
            "<!doctype html>\n"
            '<html lang="' + active_lang + '">\n'
            "<head>\n"
            '<meta charset="utf-8">\n'
            '<meta name="viewport" content="width=device-width,initial-scale=1">\n'
            "<title>R&uuml;ckgrat &middot; " + html.escape(page_title) + title_suffix + "</title>\n"
            '<link rel="icon" type="image/png" href="/hub-favicon.png">\n'
            "<style>\n" + self._CSS + "\n" + styles + "</style>\n"
            "</head>\n"
            "<body>\n"
            "<header>\n"
            '  <div class="brand">\n'
            '    <h1><img class="brand-logo" src="/hub-logo.png" alt="R">ückgrat <span id="headerCluster" class="muted" style="font-weight:400">' + header_cluster + "</span></h1>\n"
            '  <nav id="siteNav" class="site-nav hidden" aria-label="' + html.escape(i18n.translate("nav.hub_management")) + '">\n' + nav + "\n  </nav>\n"
            "  </div>\n"
            '  <div class="header-actions">\n'
            '    <select id="langSelect" class="lang-select" aria-label="' + html.escape(i18n.translate("nav.language")) + '">\n' + lang_options + "\n    </select>\n"
            '    <button id="logoutBtn" class="secondary hidden" type="button">' + html.escape(i18n.translate("nav.sign_out")) + "</button>\n"
            "  </div>\n"
            "</header>\n"
            "\n"
            "<main>\n"
            + i18n.render_template(self._LOGIN) + "\n"
            '  <div id="appContent" class="hidden">\n'
            + i18n.render_template(content) + "\n"
            "  </div>\n"
            "</main>\n"
            "\n"
            "<script>\n"
            + i18n_script + "\n"
            + self._AUTH_SCRIPT + "\n"
            + script + "\n"
            "\n"
            "window.onHubLogin = window.onHubLogin || function () { showApp(); };\n"
            "if (getToken()) { window.onHubLogin(); } else { showLogin(); }\n"
            "</" "script>\n"
            "</body>\n"
            "</html>\n"
        )
