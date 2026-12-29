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
  /* unicode-range keeps these fonts from being downloaded until Devanagari or Bengali text is shown */
  /* flag-only subset of Noto Color Emoji (OFL 1.1) for the language picker: Windows browsers draw flag emoji as letter pairs */
  @font-face {
    font-family: "Rueckgrat Flags";
    src: url("/hub-fonts/RueckgratFlags.ttf") format("truetype");
    font-display: swap;
    unicode-range: U+1F1E6-1F1FF;
  }
  @font-face {
    font-family: "Noto Sans Devanagari";
    src: url("/hub-fonts/NotoSansDevanagari-Regular.ttf") format("truetype");
    font-weight: 400 700;
    font-display: swap;
    unicode-range: U+0900-097F, U+1CD0-1CFF, U+200C-200D, U+20B9, U+25CC, U+A830-A83F;
  }
  @font-face {
    font-family: "Noto Sans Bengali";
    src: url("/hub-fonts/NotoSansBengali-Regular.ttf") format("truetype");
    font-weight: 400 700;
    font-display: swap;
    unicode-range: U+0951-0952, U+0964-0965, U+0980-09FE, U+200C-200D, U+20B9, U+25CC;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0;
    /* #233 bundled Indic fonts (see @font-face below) so Hindi and Bengali render without system fonts */
    font-family: system-ui, -apple-system, Segoe UI, Roboto, "Noto Sans Devanagari", "Noto Sans Bengali", sans-serif;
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
  .table-wrap { overflow-x: auto; max-width: 100%; }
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
  button:disabled, button:disabled:hover { opacity: 0.45; cursor: not-allowed; }
  button.secondary { background: transparent; border-color: var(--border); color: var(--text); }
  button.secondary:hover { background: #202531; }
  button.danger { background: transparent; border-color: #5c2329; color: #f87171; }
  button.danger:hover { background: #3b171b; }
  button.copy-log-btn { padding: .1rem .45rem; font-size: .76rem; margin-left: .5rem; vertical-align: middle; }
  .dbg-text-wrap { position: relative; }
  .dbg-text-wrap > button.copy-log-btn { float: right; margin: 0 0 .15rem .5rem; }
  .status-dot {
    display: inline-block;
    width: 12px;
    height: 12px;
    border-radius: 50%;
    margin-right: .4rem;
    flex-shrink: 0;
    vertical-align: middle;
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
  /* shared info icon: a small muted (i) button next to a label; its text opens in one shared popover bubble */
  button.info-hint {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    vertical-align: middle;
    width: 1.15em;
    height: 1.15em;
    margin: 0 0 0 .3em;
    padding: 0;
    border: none;
    border-radius: 50%;
    background: transparent;
    color: var(--muted);
    font-size: .95em;
    font-weight: 400;
    line-height: 1;
    cursor: pointer;
  }
  button.info-hint:hover, button.info-hint[aria-expanded="true"] { background: transparent; color: var(--text); }
  button.info-hint:focus-visible { outline: 2px solid var(--accent); outline-offset: 1px; }
  .info-hint-text { display: none; }
  /* keeps the icon on the label line of column-flex fields */
  .field-label-line { display: inline; }
  .info-popover {
    position: fixed;
    z-index: 1000;
    box-sizing: border-box;
    max-width: min(26rem, calc(100vw - 16px));
    padding: .5rem .7rem;
    border: 1px solid var(--border);
    border-radius: 8px;
    background: var(--panel);
    color: var(--text);
    box-shadow: 0 6px 20px rgba(0, 0, 0, .45);
    font-size: .82rem;
    font-weight: 400;
    line-height: 1.4;
    text-align: left;
    white-space: normal;
    overflow-wrap: anywhere;
  }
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
  .node-containers { margin-top: .35rem; display: flex; flex-direction: column; gap: .2rem; }
  .node-container-row { display: flex; align-items: center; gap: .45rem; font-size: .84rem; }
  .node-container-row .status-dot { flex: none; }
  .node-container-name { overflow-wrap: anywhere; }
  .node-container-btn { margin-left: auto; padding: .12rem .5rem; font-size: .76rem; }
  .node-status-line { display: flex; align-items: baseline; gap: .4rem; flex-wrap: wrap; font-size: .86rem; margin: .15rem 0; }
  .node-status-line .status-dot { align-self: center; }
  .node-status-label { font-weight: 600; min-width: 3.2rem; }
  .node-status-line .deploy-cancel-btn { margin-left: auto; }
  .deploy-strip .node-status-line { margin-bottom: .2rem; }
  .txt-warn { color: var(--warn); }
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
    grid-template-columns: 16px max-content minmax(0, 1fr) minmax(245px, 300px);
    grid-template-areas:
      "check name hint node"
      ". desc desc desc"
      ". models models models";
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
    min-width: 0;
    max-width: min(340px, 100%);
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
  /* the elbow lives on .tree-child. It is deliberately not placed in the grid: with grid-column/grid-row
     the grid area of the checkbox column becomes its containing block, so left: 0 started at the checkbox
     instead of the trunk and the tick sat below the checkbox, next to the description.
     Without a grid placement it is positioned against .tree-child itself: from the trunk (left 0) across
     the left padding (1.5rem) to the checkbox, at the centre of the first row (row padding + half the
     node select, the same point where the trunk of the last item ends) */
  .tree-child::after {
    content: "";
    position: absolute;
    left: 0;
    top: calc(.38rem + 18px);
    width: 1.5rem;
    border-top: 1px solid var(--border);
  }
  .tree-child:hover { background: #161a22; }
  .tree-child > input[type="checkbox"] { grid-area: check; }
  .tree-child > .service-name {
    grid-area: name;
    /* keep the label and its info icon on one line; the name column grows with the label */
    white-space: nowrap;
  }
  .tree-child > .resource-hint { grid-area: hint; }
  .tree-child > select.node-select { grid-area: node; width: 100%; min-width: 245px; }
  /* #245 sandbox node chips: a full-width sub-row under the service row, like .service-models */
  .tree-child > .node-multi-select {
    grid-area: models;
    display: flex;
    flex-wrap: wrap;
    gap: .4rem .5rem;
    align-items: center;
    margin-top: .3rem;
    min-width: 0;
  }
  .node-chip {
    display: inline-flex;
    align-items: center;
    gap: .35rem;
    padding: .28rem .55rem;
    border-radius: 7px;
    border: 1px solid var(--border);
    background: var(--bg);
    font-size: .82rem;
    cursor: pointer;
    user-select: none;
  }
  .node-chip:has(input:checked) {
    border-color: var(--accent);
    background: rgba(59, 130, 246, .14);
  }
  .node-chip:has(input:disabled) { opacity: .45; cursor: default; }
  .node-chip input[type="checkbox"] { width: 14px; height: 14px; margin: 0; }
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
  .tree-child select { min-width: 0; max-width: 100%; }
  @media (max-width: 900px) {
    .tree-child {
      grid-template-columns: 16px minmax(0, 1fr);
      grid-template-areas:
        "check name"
        ". desc"
        ". hint"
        ". node"
        ". models";
    }
    .tree-child select, .model-field select.model-select { width: 100%; max-width: 100%; }
    .model-field { flex: 1 1 100%; min-width: 0; }
    .resource-hint { text-align: left; white-space: normal; }
    .tree-parent { grid-template-columns: 20px auto minmax(0, 1fr); }
    .tree-summary { grid-column: 3; text-align: left; }
  }
  @media (max-width: 540px) {
    .tree-children { margin-left: 16px; }
  }
  .role-pills { display: flex; flex-wrap: wrap; gap: .35rem; margin: .2rem 0 .8rem; }
  .role-dot {
    display: inline-block;
    width: 12px;
    height: 12px;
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
  .usage-foot { display: flex; flex-wrap: wrap; align-items: center; gap: .3rem .6rem; }
  .dot-warn { background: var(--warn); }
  .dot-err { background: var(--err); }
  header { gap: 1rem; flex-wrap: wrap; }
  .brand { display: flex; align-items: center; gap: 1.5rem; flex-wrap: wrap; }
  .site-nav { display: flex; gap: .25rem; flex-wrap: wrap; }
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
  /* same padding, font size, line height and radius as the header buttons, so the language select and Sign out are the same height */
  .lang-select {
    appearance: none; -webkit-appearance: none;
    padding: .5rem 2.2rem .5rem .75rem;
    background-image: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='12' height='12' viewBox='0 0 12 12' fill='none' stroke='%23e6edf3' stroke-width='1.8' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M2.5 4.25L6 7.75L9.5 4.25'/%3E%3C/svg%3E");
    background-repeat: no-repeat;
    background-position: right .75rem center;
    background-size: 12px 12px;
    font-size: .9rem; line-height: 1.45; border-radius: 7px;
    height: calc(1.45 * .9rem + 1rem + 2px);
    cursor: pointer;
    font-family: "Rueckgrat Flags", system-ui, -apple-system, Segoe UI, Roboto, "Noto Sans Devanagari", "Noto Sans Bengali", sans-serif;
  }
  .lang-select option { font-family: "Rueckgrat Flags", system-ui, -apple-system, Segoe UI, Roboto, "Noto Sans Devanagari", "Noto Sans Bengali", sans-serif; }"""

    _LOGIN = r"""  <section id="loginBox" class="hidden">
    <h2 id="loginTitle">{{i18n:auth.sign_in_title}}</h2>
    <p id="loginSubtitle" class="muted">{{i18n:auth.sign_in_subtitle}}</p>
    <form id="loginForm" class="grid" style="grid-template-columns:1fr">
      <label class="field">{{i18n:auth.username}}
        <input id="loginUser" autocomplete="username" required>
      </label>
      <label class="field">{{i18n:auth.password}}
        <input id="loginPass" type="password" autocomplete="current-password">
      </label>
      <label class="field hidden" id="loginPassConfirmField">{{i18n:auth.confirm_password}}
        <input id="loginPassConfirm" type="password" autocomplete="new-password">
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

// Error details come from the Hub API in English; translate the known ones, keep the rest as sent.
function translateApiDetail(detail) {
  const text = String(detail || "");
  const fixed = {
    "Admin access required": "auth.admin_required",
    "Username already exists": "api.username_exists",
    "username already exists": "api.username_exists",
    "Password must not be empty": "api.password_empty",
    "A user without a password cannot be an admin": "users.no_password_admin_lock",
    "You cannot remove your own password": "users.cannot_remove_own_password",
    "Username must not be empty": "api.username_empty",
    "User not found": "api.user_not_found",
    "No permission given": "api.no_permission",
    "Invite not found": "api.invite_not_found",
    "You cannot remove your own admin access": "users.cannot_remove_own_admin",
    "You cannot delete your own account": "users.cannot_delete_self",
    "User database not available": "api.user_db_unavailable",
    "The last user cannot be deleted": "users.cannot_delete_last",
    "The last admin cannot lose admin access": "users.last_admin_lock",
    "The last admin cannot be deleted": "api.last_admin_delete",
    "The admin account already exists. Please sign in.": "api.admin_exists",
    "Settings file is not valid JSON": "api.settings_not_json",
    "Settings file must be a JSON object": "api.settings_not_object",
    "Protocol not found": "api.protocol_not_found",
    "Node not found": "api.node_not_found",
    "Max uses must be at least 1": "users.max_uses_invalid",
    "Days must not be negative": "api.days_negative",
    "Failed to set the password": "api.password_set_failed",
    "Failed to create the invite": "api.invite_create_failed",
    "A maintenance run is already going": "api.maintenance_running",
    "Too many login attempts. Please try again later.": "api.too_many_logins",
    "pairing_code is required": "api.pairing_code_required",
    "Enter the NOMAD host or URL": "cluster.nomad_enter_address",
    "nomad_url must be a host or http(s) URL": "api.nomad_url_invalid",
    "Could not determine the latest Rückgrat release on GitHub": "api.latest_release_unknown",
    "Hub URL could not be determined; the Hub node has not reported its LAN IP yet": "api.hub_url_unknown",
    "No Hub node is paired in the cluster to pack local source": "api.no_hub_node"
  };
  if (fixed[text]) return tr(fixed[text]);
  let m = text.match(/^Unknown node: (.+)$/);
  if (m) return tr("api.unknown_node", { node: m[1] });
  m = text.match(/^Could not reach GitHub Releases: (.+)$/);
  if (m) return tr("api.github_unreachable", { err: m[1] });
  m = text.match(/^Agent is already in mode '(.+)'$/);
  if (m) return tr("api.agent_already_mode", { mode: m[1] });
  m = text.match(/^(.+) must be between 1 and 65535$/);
  if (m) return tr("api.port_range", { name: m[1] });
  m = text.match(/^(.+) must be true or false$/);
  if (m) return tr("api.must_be_bool", { name: m[1] });
  return text;
}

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
  if (!res.ok) throw new Error(translateApiDetail(data.detail || data.error || ("HTTP " + res.status)));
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
  document.getElementById("loginPassConfirmField").classList.toggle("hidden", !adminSetupNeeded);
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
  sandbox: "#10b981",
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
      throw new Error(d.detail ? translateApiDetail(d.detail) : tr("auth.signup_failed"));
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
  const confirm = document.getElementById("loginPassConfirm");
  if (user_passwd !== confirm.value) {
    msg.className = "msg err";
    msg.textContent = tr("auth.passwords_mismatch");
    confirm.focus();
    return;
  }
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
      throw new Error(d.detail ? translateApiDetail(d.detail) : tr("auth.create_admin_failed"));
    }
    const login = await fetch("/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ user_name: user_name, user_passwd: user_passwd }),
    });
    if (!login.ok) throw new Error(tr("auth.account_created"));
    setToken((await login.json()).access_token);
    document.getElementById("loginPass").value = "";
    document.getElementById("loginPassConfirm").value = "";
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
  btn.textContent = ok ? tr("common.copied") : tr("common.copy_failed");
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

// ---- node cards (Dashboard and Cluster): separate Agent and Stack status lines -----------------
const SELF_UPDATE_ERROR_PREFIX = "Self-update failed:";

function nodeAgentVersion(v) {
  v = String(v || "").trim();
  return v ? ("v" + v.replace(/^v/, "")) : "";
}

function nodeErrorTimeHtml(at) {
  if (!at) return "";
  const d = new Date(at);
  if (isNaN(d)) return "";
  return ' <span class="muted">(' + escapeHtml(tr("common.error_at", { time: d.toLocaleString(RG_LANG) })) + ')</span>';
}

function nodeLogHref(nodeId, service) {
  return "/logs?node_id=" + encodeURIComponent(nodeId) + "&service=" + encodeURIComponent(service) + "&since=7d";
}

function nodeViewLogHtml(nodeId, service) {
  return ' &middot; <a class="manage-link" href="' + nodeLogHref(nodeId, service) + '">' + escapeHtml(tr("nodes.view_log")) + '</a>';
}

function nodeModeLabel(mode) {
  if (mode === "hub") return tr("nodes.mode_hub");
  if (mode === "worker") return tr("nodes.mode_worker");
  return mode || "";
}

function nodeStatusLineHtml(labelKey, dot, bodyHtml, extraHtml) {
  return '<div class="node-status-line">' +
    '<span class="status-dot ' + dot + '"></span>' +
    '<span class="node-status-label">' + escapeHtml(tr(labelKey)) + '</span>' +
    '<span class="node-status-text">' + bodyHtml + '</span>' +
    (extraHtml || "") +
    '</div>';
}

function isSelfUpdateError(n) {
  return String(n.last_error || "").startsWith(SELF_UPDATE_ERROR_PREFIX);
}

// Agent line: version, then "update to vX queued", "update failed: reason (at time) · View log", or "up to date".
function renderNodeAgentLine(n) {
  const parts = [];
  const version = nodeAgentVersion(n.agent_version);
  parts.push(version ? escapeHtml(version) : '<span class="muted">' + escapeHtml(tr("nodes.agent_version_unknown")) + '</span>');
  const pending = String(n.agent_update_pending || "");
  // Still queued after a transient failure (e.g. HTTP 403): being retried, not failed.
  const retrying = !!pending && !!n.agent_update_retrying;
  const failed = isSelfUpdateError(n) && !pending;
  let dot = n.online ? "dot-ok" : "dot-off";
  if (failed) {
    dot = "dot-err";
    parts.push('<span class="txt-err">' + escapeHtml(tr("nodes.agent_failed")) + '</span>' + nodeErrorTimeHtml(n.last_error_at));
  }
  if (pending) {
    dot = "dot-warn";
    if (n.agent_update_waiting) {
      parts.push('<span class="txt-warn">' + escapeHtml(tr("nodes.agent_update_waiting_binary", { version: nodeAgentVersion(pending) })) + '</span>');
    } else {
      parts.push('<span class="txt-warn">' + escapeHtml(tr("nodes.agent_update_queued", { version: nodeAgentVersion(pending) })) + '</span>');
      if (retrying) parts.push('<span class="txt-warn">' + escapeHtml(tr("nodes.agent_retrying")) + '</span>');
    }
  }
  let tail = "";
  if (failed || retrying) tail = nodeViewLogHtml(n.node_id, "agent-update");
  else if (!pending) parts.push('<span class="muted">' + escapeHtml(tr("nodes.agent_no_update")) + '</span>');
  return nodeStatusLineHtml("nodes.agent", dot, parts.join(' <span class="muted">&middot;</span> ') + tail);
}

// Deploy progress messages come from the agent in English; translate the known ones, keep the rest as sent.
function translateDeployMessage(message) {
  const fixed = {
    "Canceled by user": "nodes.msg_canceled_by_user",
    "Queued for deployment": "nodes.msg_queued",
    "Preparing stack files...": "nodes.msg_preparing",
    "Deployment finished": "nodes.msg_finished",
    "Deployment failed, rolled back to previous stack": "nodes.msg_failed_rolled_back",
    "Deployment failed": "nodes.msg_failed",
    "Starting containers...": "nodes.msg_starting",
    "Downloading source tarball...": "nodes.msg_downloading_source",
    "Building and starting containers...": "nodes.msg_building",
    "Extracting source tarball...": "nodes.msg_extracting",
    "Cancel requested\u2026": "nodes.msg_cancel_requested"
  };
  if (fixed[message]) return tr(fixed[message]);
  let m = message.match(/^Downloading source tarball\.\.\. (.*)$/);
  if (m) return tr("nodes.msg_downloading_source") + " " + m[1];
  m = message.match(/^Downloading (.+?)( \(\d+\/\d+\))?: already present$/);
  if (m) return tr("nodes.msg_model_present", { model: m[1] + (m[2] || "") });
  m = message.match(/^Downloading (.+?)( \(\d+\/\d+\))?(?:: (.*)?)?(\.\.\.)?$/);
  if (m && /^Downloading /.test(message)) {
    const model = m[1] + (m[2] || "");
    return m[3] ? tr("nodes.msg_model_progress", { model: model, progress: m[3] }) : tr("nodes.msg_model_downloading", { model: model });
  }
  return message;
}

function nodeStackPhase(status) {
  const keys = {
    "Synced": "nodes.stack_deployed",
    "Pending": "nodes.stack_pending",
    "Queued": "nodes.stack_queued",
    "Downloading": "nodes.stack_downloading",
    "Downloading models": "nodes.stack_downloading_models",
    "Extracting": "nodes.stack_extracting",
    "Building": "nodes.stack_building",
    "Starting": "nodes.stack_starting",
    "Failed": "nodes.stack_failed",
    "Canceled": "nodes.stack_canceled",
    "Canceling\u2026": "nodes.stack_canceling"
  };
  return keys[status] ? tr(keys[status]) : status;
}

function fmtElapsed(startedAt) {
  const start = Number(startedAt) || 0;
  if (!start) return "";
  const secs = Math.max(0, Math.floor(Date.now() / 1000 - start));
  const m = Math.floor(secs / 60);
  const sec = secs % 60;
  if (m >= 60) return Math.floor(m / 60) + "h " + (m % 60) + "m";
  return m > 0 ? (m + "m " + String(sec).padStart(2, "0") + "s") : (sec + "s");
}

function updateDeployElapsed() {
  document.querySelectorAll(".deploy-elapsed[data-started]").forEach(el => {
    const text = fmtElapsed(el.getAttribute("data-started"));
    el.textContent = text ? (" \u00b7 " + text) : "";
  });
}

function deployBarHtml(d, finished) {
  // Determinate bar while the agent reports a known total (model downloads); otherwise the sliding bar.
  const pct = d ? Number(d.progress_pct) : NaN;
  if (!finished && d && Number(d.progress_total_bytes) > 0 && Number.isFinite(pct) && pct >= 0) {
    const width = Math.max(0, Math.min(100, pct)).toFixed(1);
    return '<div class="deploy-bar determinate"><span style="width:' + width + '%"></span></div>';
  }
  return '<div class="deploy-bar"><span></span></div>';
}

// Stack line: the deploy phase with its progress bar and elapsed time; a failure points to the deploy log in Logs.
// withCancel adds the Cluster page's Cancel button while a deploy can still be canceled.
function renderNodeStackLine(n, withCancel) {
  const status = n.deploy_status || (n.synced ? "Synced" : "Pending");
  const synced = status === "Synced";
  const d = n.deploy || {};
  const nid = escapeHtml(n.node_id);
  const failed = status === "Failed";
  const canceled = status === "Canceled";
  const canceling = status === "Canceling\u2026";
  const active = !synced && !failed && !canceled && status !== "Pending";
  let dot = "dot-ok";
  if (failed) dot = "dot-err";
  else if (canceled || canceling) dot = "dot-warn";
  else if (!synced) dot = status === "Pending" ? "dot-off" : "dot-warn";
  else if (!n.online) dot = "dot-off";
  // Deployed, but the node is still initialising (or its stack stopped): not ready yet, so amber instead of green.
  else if (n.runtime_state === "initialising" || n.runtime_state === "stopped" || n.runtime_state === "degraded") dot = "dot-warn";

  let phase = escapeHtml(nodeStackPhase(status));
  if (failed) phase = '<span class="txt-err">' + phase + '</span>';
  const parts = [phase];
  const runtime = { stopped: "nodes.runtime_stopped", initialising: "nodes.runtime_initialising", ready: "nodes.runtime_ready", degraded: "nodes.runtime_degraded" };
  if (synced && runtime[n.runtime_state]) parts.push(escapeHtml(tr(runtime[n.runtime_state])));

  let message = translateDeployMessage(d.message || "");
  if (status === "Pending") message = tr("nodes.stack_pending_hint");
  if (status === "Queued" && !message) message = tr("nodes.stack_queued_hint");
  if (canceled && !message) message = tr("nodes.stack_canceled_hint");
  if (canceling && !message) message = tr("nodes.stack_canceling_hint");
  if (synced || failed) message = "";
  const started = (active && !canceling && Number(d.started_at) > 0) ? String(Number(d.started_at)) : "";
  let body = parts.join(' <span class="muted">&middot;</span> ');
  if (started) body += '<span class="muted deploy-elapsed" data-started="' + escapeHtml(started) + '"></span>';
  if (message) body += ' <span class="muted">&middot; ' + escapeHtml(message) + '</span>';
  if (failed) {
    const err = String(d.error || "").split("\n").filter(l => l.trim()).pop() || "";
    if (err) body += ' <span class="muted" title="' + escapeHtml(String(d.error || "")) + '">&middot; ' + escapeHtml(err.length > 90 ? err.slice(0, 90) + "\u2026" : err) + '</span>';
    body += nodeViewLogHtml(n.node_id, "deploy");
  }
  const canCancel = withCancel && !synced && !failed && !canceled && !canceling;
  const cancel = canCancel
    ? '<button type="button" class="secondary deploy-cancel-btn" data-cancel-node="' + nid + '">' + escapeHtml(tr("common.cancel")) + '</button>'
    : "";
  const cls = "deploy-strip" + (failed ? " failed" : "") + (canceled ? " canceled" : "") + (canceling ? " canceling" : "");
  const bar = synced ? "" : deployBarHtml(d, failed || canceled);
  return '<div class="' + cls + '">' + nodeStatusLineHtml("nodes.stack", dot, body, cancel) + bar + '</div>';
}

function nodeContainerRunning(c) {
  const state = String((c && (c.state || c.status)) || "").toLowerCase();
  return state === "running" || state.startsWith("running") || state === "up" || state.startsWith("up ");
}

// "4 / 4 containers"; the container names and states are in the tooltip.
function fmtNodeContainers(list) {
  if (!Array.isArray(list) || !list.length) return '<span class="muted">' + escapeHtml(tr("nodes.no_containers")) + '</span>';
  const running = list.filter(nodeContainerRunning).length;
  const tip = list.map(c => (c.name || c.service || "?") + ": " + (c.state || c.status || "unknown")).join(" \u00b7 ");
  return '<span title="' + escapeHtml(tip) + '">' +
    escapeHtml(tr("nodes.containers_count", { running: running, total: list.length })) + '</span>';
}

// The dot of a node's name: grey when offline, amber when the node is deployed but one of its stack containers
// is stopped (degraded), green otherwise.
function nodeHeadDotClass(n) {
  if (!n.online) return "dot-offline";
  return n.runtime_state === "degraded" ? "dot-warn" : "dot-ok";
}

// Shared info icon (i) next to a label: the button holds its translated text in .info-hint-text.
// For markup built in JS: infoHintHtml(tr("key")). One popover for the whole page; click again,
// click outside or Escape closes it.
function infoHintHtml(text) {
  const t = escapeHtml(text);
  return '<button type="button" class="info-hint" aria-expanded="false" aria-label="' + t + '">' +
    '<span aria-hidden="true">&#9432;</span><span class="info-hint-text">' + t + '</span></button>';
}

const InfoHintPopover = {
  pop: null,
  button: null,

  element() {
    if (!this.pop) {
      this.pop = document.createElement("div");
      this.pop.className = "info-popover hidden";
      this.pop.setAttribute("role", "tooltip");
      document.body.appendChild(this.pop);
    }
    return this.pop;
  },

  close() {
    if (this.button) this.button.setAttribute("aria-expanded", "false");
    this.button = null;
    if (this.pop) this.pop.classList.add("hidden");
  },

  open(button) {
    const pop = this.element();
    this.close();
    const text = button.querySelector(".info-hint-text");
    pop.textContent = text ? text.textContent : (button.getAttribute("aria-label") || "");
    pop.classList.remove("hidden");
    this.button = button;
    button.setAttribute("aria-expanded", "true");
    this.place();
  },

  // Below the icon, or above it when there is no room; always kept inside the viewport.
  place() {
    if (!this.button || !this.pop) return;
    if (!this.button.isConnected) { this.close(); return; }
    const margin = 8;
    const r = this.button.getBoundingClientRect();
    const w = this.pop.offsetWidth;
    const h = this.pop.offsetHeight;
    let left = r.left + r.width / 2 - w / 2;
    left = Math.max(margin, Math.min(left, window.innerWidth - w - margin));
    let top = r.bottom + 6;
    if (top + h > window.innerHeight - margin && r.top - 6 - h >= margin) top = r.top - 6 - h;
    top = Math.max(margin, Math.min(top, window.innerHeight - h - margin));
    this.pop.style.left = Math.round(left) + "px";
    this.pop.style.top = Math.round(top) + "px";
  },
};

document.addEventListener("click", (e) => {
  const button = e.target.closest ? e.target.closest("button.info-hint") : null;
  if (button) {
    // inside a <label>, the click must not toggle or focus the labelled input
    e.preventDefault();
    e.stopPropagation();
    if (InfoHintPopover.button === button) InfoHintPopover.close();
    else InfoHintPopover.open(button);
    return;
  }
  if (InfoHintPopover.pop && InfoHintPopover.pop.contains(e.target)) return;
  InfoHintPopover.close();
});
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && InfoHintPopover.button) {
    const button = InfoHintPopover.button;
    InfoHintPopover.close();
    button.focus();
  }
});
window.addEventListener("resize", () => InfoHintPopover.place());
window.addEventListener("scroll", () => InfoHintPopover.place(), true);

// Errors that are neither agent self-update nor stack failures stay visible on their own line.
function renderNodeOtherError(n) {
  const err = String(n.last_error || "");
  if (!err || isSelfUpdateError(n)) return "";
  return '<div class="msg err">' + escapeHtml(tr("nodes.last_error")) + ": " + escapeHtml(err) + nodeErrorTimeHtml(n.last_error_at) + '</div>';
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
            + html.escape(WebI18n.picker_label(code)) + "</option>"
            for code, _native in WebI18n.supported_languages()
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
