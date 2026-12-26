from __future__ import annotations

from .hub_shell import HubShell


class LogsPage:
    """Renders the Hub Management Logs sub-site (/logs): one combined, filterable log view over all paired
    nodes, loaded from /api/cluster/logs."""

    _STYLES = r"""
  .log-verbosity {
    display: flex; align-items: end; gap: .6rem .75rem; flex-wrap: wrap;
    border: 1px solid var(--border); border-radius: 8px; padding: .6rem .85rem; margin-bottom: 1rem;
  }
  .log-verbosity label.field { min-width: 170px; }
  .log-verbosity .hint { font-size: .82rem; color: var(--muted); padding: .5rem 0; }
  .log-verbosity .state { font-size: .82rem; padding: .5rem 0; color: #4ade80; }
  .log-verbosity .state.err { color: #f87171; }
  .log-filters { display: flex; gap: .6rem .75rem; flex-wrap: wrap; align-items: end; margin-bottom: 1rem; }
  .log-filters label.field { min-width: 130px; }
  .log-filters label.field.search { flex: 1 1 220px; }
  .log-filters .check { display: inline-flex; align-items: center; gap: .35rem; font-size: .86rem; color: var(--text); padding: .5rem 0; cursor: pointer; }
  .log-filters input[type="checkbox"] { width: 16px; height: 16px; margin: 0; accent-color: var(--accent); cursor: pointer; }
  .log-filters button { padding: .5rem .8rem; }
  .log-banner {
    border: 1px solid #6b4f12;
    background: #2a2110;
    color: #fbbf24;
    border-radius: 8px;
    padding: .55rem .85rem;
    font-size: .86rem;
    margin-bottom: .75rem;
  }
  .log-meta { display: flex; justify-content: space-between; gap: .75rem; flex-wrap: wrap; font-size: .82rem; color: var(--muted); margin-bottom: .4rem; }
  .log-view {
    background: #0a0c10;
    border: 1px solid var(--border);
    border-radius: 8px;
    height: calc(100vh - 330px);
    min-height: 320px;
    overflow: auto;
    font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
    font-size: .8rem;
    line-height: 1.5;
    padding: .5rem 0;
  }
  .log-line { display: flex; gap: .5rem; padding: 0 .75rem; white-space: pre-wrap; word-break: break-word; }
  .log-line:hover { background: #12161e; }
  .log-ts { color: var(--muted); flex: 0 0 auto; font-variant-numeric: tabular-nums; }
  .log-badge { flex: 0 0 auto; border-radius: 4px; padding: 0 .35rem; font-size: .74rem; line-height: 1.6; align-self: flex-start; }
  .log-node { background: #1d2636; }
  .log-svc { background: #1b1f28; border: 1px solid var(--border); }
  .log-text { flex: 1 1 auto; color: #d5d9e2; }
  .log-line.lvl-error .log-text { color: #f87171; }
  .log-line.lvl-warn .log-text { color: #fbbf24; }
  .log-line.lvl-debug .log-text { color: var(--muted); }
  .log-empty { color: var(--muted); padding: .5rem .75rem; }
  .log-paused { color: #fbbf24; }
"""

    _CONTENT = r"""    <section id="logsSection">
      <div class="log-verbosity">
        <label class="field"><span class="field-label-line">{{i18n:logs.log_level_label}} <button type="button" class="info-hint" aria-expanded="false" aria-label="{{i18n:logs.log_level_hint}}"><span aria-hidden="true">&#9432;</span><span class="info-hint-text">{{i18n:logs.log_level_hint}}</span></button></span>
          <select id="hubLogLevel" disabled>
            <option value="debug">{{i18n:logs.level_debug}}</option>
            <option value="info">{{i18n:logs.level_info}}</option>
            <option value="warning">{{i18n:logs.level_warning}}</option>
            <option value="error">{{i18n:logs.level_error}}</option>
            <option value="critical">{{i18n:logs.level_critical}}</option>
          </select>
        </label>
        <span class="state" id="hubLogLevelState"></span>
      </div>
      <div class="log-filters">
        <label class="field">{{i18n:logs.node}}
          <select id="logNode"><option value="">{{i18n:logs.all_online_nodes}}</option></select>
        </label>
        <label class="field">{{i18n:logs.service}}
          <select id="logService"><option value="">{{i18n:logs.all_services}}</option></select>
        </label>
        <label class="field">{{i18n:logs.filter_lines}}
          <select id="logLevel">
            <option value="">{{i18n:common.all}}</option>
            <option value="error">{{i18n:logs.level_error}}</option>
            <option value="warn+">{{i18n:logs.level_warn_plus}}</option>
            <option value="info+">{{i18n:logs.level_info_plus}}</option>
            <option value="debug">{{i18n:logs.level_debug}}</option>
          </select>
        </label>
        <label class="field">{{i18n:analytics.time_range}}
          <select id="logSince">
            <option value="15m">{{i18n:logs.since_15m}}</option>
            <option value="1h" selected>{{i18n:logs.since_1h}}</option>
            <option value="6h">{{i18n:logs.since_6h}}</option>
            <option value="24h">{{i18n:logs.since_24h}}</option>
          </select>
        </label>
        <label class="field search">{{i18n:logs.search}}
          <input id="logSearch" type="search" autocomplete="off" placeholder="{{i18n:logs.search_placeholder}}">
        </label>
        <label class="check"><input type="checkbox" id="logIncludeAgent" checked> {{i18n:logs.include_agent}}</label>
        <label class="check"><input type="checkbox" id="logLive" checked> {{i18n:logs.live}}</label>
        <button type="button" class="secondary" id="logRefresh">{{i18n:common.refresh}}</button>
        <button type="button" class="secondary" id="logDownload">{{i18n:common.download}}</button>
        <button type="button" class="secondary" id="logCopy">{{i18n:common.copy}}</button>
      </div>
      <div id="logBanner" class="log-banner hidden"></div>
      <div class="log-meta">
        <span id="logCount">{{i18n:logs.loading}}</span>
        <span id="logState"></span>
      </div>
      <div id="logView" class="log-view"><div class="log-empty">{{i18n:logs.loading}}</div></div>
    </section>
"""

    _SCRIPT = r"""
const LOG_REFRESH_MS = 3000;
const LOG_NODE_COLORS = ["#60a5fa", "#a78bfa", "#2dd4bf", "#f472b6", "#fbbf24", "#4ade80", "#fb923c", "#38bdf8"];
let logEntries = [];
let logTimer = null;
let logSearchTimer = null;
let logLoading = false;
let logReloadQueued = false;
let logKnownServices = [];

function logNodeColor(nodeId) {
  let hash = 0;
  for (const ch of String(nodeId || "")) hash = (hash * 31 + ch.charCodeAt(0)) >>> 0;
  return LOG_NODE_COLORS[hash % LOG_NODE_COLORS.length];
}

function logLocalTime(ts) {
  if (!ts) return "".padEnd(23);
  const d = new Date(ts);
  if (isNaN(d.getTime())) return ts;
  const p = (n, w) => String(n).padStart(w || 2, "0");
  return d.getFullYear() + "-" + p(d.getMonth() + 1) + "-" + p(d.getDate()) + " " +
    p(d.getHours()) + ":" + p(d.getMinutes()) + ":" + p(d.getSeconds()) + "." + p(d.getMilliseconds(), 3);
}

function logQuery() {
  const params = new URLSearchParams();
  const node = document.getElementById("logNode").value;
  const service = document.getElementById("logService").value;
  const level = document.getElementById("logLevel").value;
  const q = document.getElementById("logSearch").value.trim();
  if (node) params.set("node_id", node);
  if (service) params.set("service", service);
  if (level) params.set("level", level);
  if (q) params.set("q", q);
  params.set("since", document.getElementById("logSince").value);
  params.set("include_agent", document.getElementById("logIncludeAgent").checked ? "true" : "false");
  return params.toString();
}

function fillSelect(select, values, allLabel, labelOf, valueOf) {
  const current = select.value;
  const options = ['<option value="">' + escapeHtml(allLabel) + '</option>'];
  for (const v of values) {
    options.push('<option value="' + escapeHtml(valueOf(v)) + '">' + escapeHtml(labelOf(v)) + '</option>');
  }
  select.innerHTML = options.join("");
  if ([...select.options].some(o => o.value === current)) select.value = current;
}

// The Hub records deploy runs as "deploy" and agent self-update failures as "agent-update" (Deploy source).
function logServiceLabel(s) {
  if (s === "deploy") return tr("logs.service_deploy");
  if (s === "agent-update") return tr("logs.service_agent_update");
  return s;
}

// Links from the node cards open /logs?node_id=...&service=deploy|agent-update&since=...
function applyLogQueryFromUrl() {
  const params = new URLSearchParams(window.location.search);
  const preset = { node_id: "logNode", service: "logService", since: "logSince", level: "logLevel", q: "logSearch" };
  for (const key of Object.keys(preset)) {
    const value = params.get(key);
    if (value === null) continue;
    const el = document.getElementById(preset[key]);
    if (el.tagName === "SELECT") {
      if (![...el.options].some(o => o.value === value)) el.add(new Option(key === "service" ? logServiceLabel(value) : value, value));
    }
    el.value = value;
  }
}

function renderLogFilters(data) {
  fillSelect(document.getElementById("logNode"), data.nodes || [], tr("logs.all_online_nodes"),
    n => (n.hostname || n.node_id) + (n.online ? "" : " " + tr("logs.offline_suffix")), n => n.node_id);
  for (const s of data.services || []) if (!logKnownServices.includes(s)) logKnownServices.push(s);
  logKnownServices.sort();
  fillSelect(document.getElementById("logService"), logKnownServices, tr("logs.all_services"), logServiceLabel, s => s);
}

function renderLogs(data) {
  logEntries = data.entries || [];
  const view = document.getElementById("logView");
  const atBottom = view.scrollHeight - view.scrollTop - view.clientHeight < 24;
  const previousTop = view.scrollTop;
  if (!logEntries.length) {
    view.innerHTML = '<div class="log-empty">' + escapeHtml(tr("logs.no_lines")) + '</div>';
  } else {
    view.innerHTML = logEntries.map(e => {
      const lvl = ["error", "warn", "info", "debug"].includes(e.level) ? " lvl-" + e.level : "";
      return '<div class="log-line' + lvl + '">' +
        '<span class="log-ts">' + escapeHtml(logLocalTime(e.ts)) + '</span>' +
        '<span class="log-badge log-node" style="color:' + logNodeColor(e.node_id) + '">' + escapeHtml(e.node || e.node_id) + '</span>' +
        '<span class="log-badge log-svc">' + escapeHtml(e.service ? logServiceLabel(e.service) : "-") + '</span>' +
        '<span class="log-text">' + escapeHtml(e.line) + '</span>' +
        '</div>';
    }).join("");
  }
  if (atBottom) view.scrollTop = view.scrollHeight; else view.scrollTop = previousTop;

  const warnings = data.warnings || [];
  const banner = document.getElementById("logBanner");
  banner.textContent = warnings.map(w => (w.node || w.node_id) + ": " + w.message).join(" · ");
  banner.classList.toggle("hidden", !warnings.length);

  let count = tr(logEntries.length === 1 ? "logs.line_one" : "logs.line_many", { count: logEntries.length });
  if (data.truncated) count += " " + tr("logs.showing_newest");
  document.getElementById("logCount").textContent = count;
}

function logScrolledUp() {
  const view = document.getElementById("logView");
  return view.scrollHeight - view.scrollTop - view.clientHeight >= 24;
}

function updateLogState() {
  const live = document.getElementById("logLive").checked;
  const el = document.getElementById("logState");
  if (!live) { el.textContent = ""; el.className = ""; return; }
  const paused = logScrolledUp();
  el.textContent = paused ? tr("logs.live_paused") : tr("logs.live_refreshing");
  el.className = paused ? "log-paused" : "";
}

async function loadLogs() {
  if (logLoading) { logReloadQueued = true; return; }
  logLoading = true;
  try {
    const data = await apiFetch("/api/cluster/logs?" + logQuery());
    showApp();
    renderLogFilters(data);
    renderLogs(data);
  } catch (err) {
    if (err.message !== "Unauthorized") {
      const banner = document.getElementById("logBanner");
      banner.textContent = tr("logs.load_failed", { err: err.message });
      banner.classList.remove("hidden");
    }
  } finally {
    logLoading = false;
    updateLogState();
    if (logReloadQueued) { logReloadQueued = false; loadLogs(); }
  }
}

function scheduleLiveLogs() {
  if (logTimer) clearInterval(logTimer);
  logTimer = setInterval(() => {
    if (!document.getElementById("logLive").checked || document.hidden) return;
    if (logScrolledUp()) { updateLogState(); return; }
    loadLogs();
  }, LOG_REFRESH_MS);
}

for (const id of ["logNode", "logService", "logLevel", "logSince", "logIncludeAgent"]) {
  document.getElementById(id).addEventListener("change", loadLogs);
}
document.getElementById("logSearch").addEventListener("input", () => {
  clearTimeout(logSearchTimer);
  logSearchTimer = setTimeout(loadLogs, 300);
});
document.getElementById("logLive").addEventListener("change", () => {
  updateLogState();
  if (document.getElementById("logLive").checked && !logScrolledUp()) loadLogs();
});
document.getElementById("logView").addEventListener("scroll", updateLogState);
document.getElementById("logRefresh").addEventListener("click", loadLogs);
function formatLogsText() {
  return logEntries.map(e =>
    [e.ts, e.node || e.node_id, e.service, e.level, e.line].join("\t")).join("\n") + "\n";
}
document.getElementById("logCopy").addEventListener("click", async e => {
  const btn = e.currentTarget;
  btn.textContent = (await copyToClipboard(formatLogsText())) ? tr("common.copied") : tr("common.copy_failed");
  clearTimeout(btn._copyTimer);
  btn._copyTimer = setTimeout(() => { btn.textContent = tr("common.copy"); }, 1200);
});
document.getElementById("logDownload").addEventListener("click", () => {
  const text = formatLogsText();
  const url = URL.createObjectURL(new Blob([text], { type: "text/plain" }));
  const a = document.createElement("a");
  a.href = url;
  a.download = "rueckgrat-logs-" + new Date().toISOString().slice(0, 19).replace(/[:T]/g, "-") + ".txt";
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
});

// #326 live log level of the hub and its nodes: loaded on sign-in, saved on change (no Save button)
let hubLogLevelTimer = null;

function showHubLogLevelState(text, error) {
  const el = document.getElementById("hubLogLevelState");
  el.textContent = text;
  el.className = error ? "state err" : "state";
  clearTimeout(hubLogLevelTimer);
  if (text && !error) hubLogLevelTimer = setTimeout(() => { el.textContent = ""; }, 5000);
}

async function loadHubLogLevel() {
  const select = document.getElementById("hubLogLevel");
  try {
    const data = await apiFetch("/api/cluster/log-level");
    if ([...select.options].some(o => o.value === data.level)) select.value = data.level;
    select.disabled = false;
  } catch (err) {
    if (err.message !== "Unauthorized") showHubLogLevelState(tr("logs.level_load_failed", { err: err.message }), true);
  }
}

async function saveHubLogLevel() {
  const select = document.getElementById("hubLogLevel");
  select.disabled = true;
  try {
    const data = await apiFetch("/api/cluster/log-level", { method: "PUT", body: JSON.stringify({ level: select.value }) });
    select.value = data.level;
    showHubLogLevelState(tr("logs.level_saved"), false);
  } catch (err) {
    if (err.message !== "Unauthorized") showHubLogLevelState(tr("logs.level_save_failed", { err: err.message }), true);
    loadHubLogLevel();
  } finally {
    select.disabled = false;
  }
}

document.getElementById("hubLogLevel").addEventListener("change", saveHubLogLevel);

window.onHubLogin = () => { applyLogQueryFromUrl(); loadLogs(); scheduleLiveLogs(); loadHubLogLevel(); };
"""

    def __init__(self, shell: HubShell | None = None) -> None:
        self._shell = shell or HubShell()

    def render(self, cluster_name: str = "", lang: str = "en") -> str:
        return self._shell.render(
            active="logs",
            title="Logs",
            title_key="nav.logs",
            cluster_name=cluster_name,
            lang=lang,
            content=self._CONTENT,
            styles=self._STYLES,
            script=self._SCRIPT,
        )
