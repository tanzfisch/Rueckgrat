from __future__ import annotations

from .hub_shell import HubShell


class DebugPage:
    """Renders the Hub Management Debug sub-site (/debug): the debug commands of the old hub management tool.
    Offline Simulation (the former hub management's "offline simulate") and Maintenance ("maintenance status" and "maintenance run").
    The agent protocols ("protocol list", "protocol show" and "protocol tools") are on their own Protocols sub-site (/protocols),
    which shares these styles and script helpers."""

    _STYLES = r"""
  .dbg-head { display: flex; align-items: baseline; gap: .75rem; flex-wrap: wrap; margin-bottom: .4rem; }
  .dbg-head h2 { margin: 0; }
  .dbg-hint { font-size: .84rem; color: var(--muted); margin: .2rem 0 .9rem; }
  .dbg-state { font-size: .82rem; color: #4ade80; }
  .dbg-state.err { color: #f87171; }
  .dbg-switch { display: inline-flex; align-items: center; gap: .6rem; cursor: pointer; font-size: .92rem; }
  .dbg-switch input { position: absolute; opacity: 0; width: 0; height: 0; }
  .dbg-switch .track { width: 40px; height: 22px; border-radius: 999px; background: #2a3040; border: 1px solid var(--border); position: relative; transition: background .15s; }
  .dbg-switch .track::after { content: ""; position: absolute; top: 2px; left: 2px; width: 16px; height: 16px; border-radius: 50%; background: #c9cfdb; transition: left .15s; }
  .dbg-switch input:checked + .track { background: #b45309; }
  .dbg-switch input:checked + .track::after { left: 20px; background: #fff; }
  .dbg-switch input:disabled + .track { opacity: .5; }
  .dbg-switch input:focus-visible + .track { outline: 2px solid var(--accent); outline-offset: 2px; }
  .dbg-row { display: flex; align-items: center; gap: .75rem; flex-wrap: wrap; }
  .dbg-filters { display: flex; gap: .6rem .75rem; flex-wrap: wrap; align-items: end; margin: .9rem 0; }
  .dbg-filters label.field { min-width: 160px; }
  .dbg-filters button { padding: .5rem .9rem; }
  table.dbg-table { width: 100%; border-collapse: collapse; font-size: .86rem; }
  table.dbg-table th, table.dbg-table td { text-align: left; padding: .4rem .55rem; border-bottom: 1px solid var(--border); vertical-align: top; }
  table.dbg-table th { color: var(--muted); font-weight: 500; font-size: .8rem; }
  table.dbg-table td.num, table.dbg-table th.num { text-align: right; font-variant-numeric: tabular-nums; }
  table.dbg-table tr.clickable { cursor: pointer; }
  table.dbg-table tr.clickable:hover td { background: #12161e; }
  table.dbg-table tr.selected td { background: #1d2636; }
  .dbg-empty { color: var(--muted); padding: .5rem 0; font-size: .86rem; }
  .dbg-badge { display: inline-block; border-radius: 999px; padding: 0 .55rem; font-size: .76rem; border: 1px solid var(--border); background: var(--panel-alt); }
  .dbg-badge.ok { color: #4ade80; border-color: #1f5a36; }
  .dbg-badge.warn { color: #fbbf24; border-color: #6b4f12; }
  .dbg-badge.err { color: #f87171; border-color: #6b2424; }
  .dbg-badge.run { color: #60a5fa; border-color: #1e3a6e; }
  .dbg-run { margin-top: .6rem; font-size: .86rem; }
  .dbg-tabs { margin: .2rem 0 1rem; }
  .dbg-detail { margin-top: 1rem; border: 1px solid var(--border); border-radius: 8px; background: var(--panel-alt); padding: .9rem 1rem; }
  .dbg-detail h3 { margin: 0 0 .3rem; font-size: 1rem; }
  .dbg-detail h4 { margin: 1rem 0 .35rem; font-size: .88rem; color: var(--muted); font-weight: 600; }
  .dbg-detail-head { display: flex; justify-content: space-between; align-items: center; gap: .75rem; flex-wrap: wrap; }
  .dbg-detail .check { display: inline-flex; align-items: center; gap: .35rem; font-size: .84rem; cursor: pointer; }
  .dbg-mono { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: .8rem; }
  .dbg-plan { margin: 0; padding-left: 1.2rem; }
  .dbg-plan li { margin: .1rem 0; }
  pre.dbg-text { margin: .15rem 0 0; white-space: pre-wrap; word-break: break-word; font-family: inherit; }
  pre.dbg-text.clipped { display: -webkit-box; -webkit-line-clamp: 3; -webkit-box-orient: vertical; overflow: hidden; }
  .dbg-line-failed td { color: #f87171; }
  .dbg-worker { padding-left: 1.4rem !important; }
  .dbg-kv { color: var(--muted); }
  .dbg-out { margin-top: .25rem; }
"""

    _CONTENT = r"""    <section id="debugOffline">
      <div class="dbg-head"><h2>{{i18n:debug.offline_title}}</h2><span class="dbg-state" id="offlineState"></span></div>
      <label class="dbg-switch">
        <input type="checkbox" id="offlineToggle" disabled>
        <span class="track"></span>
        <span id="offlineLabel">{{i18n:debug.offline_label}}</span> <button type="button" class="info-hint" aria-expanded="false" aria-label="{{i18n:debug.offline_hint}}"><span aria-hidden="true">&#9432;</span><span class="info-hint-text">{{i18n:debug.offline_hint}}</span></button>
      </label>
    </section>

    <section id="debugMaintenance">
      <div class="dbg-head"><h2>{{i18n:debug.maint_title}}</h2><span class="dbg-state" id="maintState"></span></div>
      <p class="dbg-hint" id="maintWindow">{{i18n:common.loading}}</p>
      <div class="table-wrap">
      <table class="dbg-table" id="maintJobs">
        <thead><tr><th>{{i18n:debug.col_job}}</th><th>{{i18n:debug.col_done}}</th><th>{{i18n:debug.col_waiting}}</th><th>{{i18n:debug.col_details}}</th></tr></thead>
        <tbody><tr><td colspan="4" class="dbg-empty">{{i18n:common.loading}}</td></tr></tbody>
      </table>
      </div>
      <div class="dbg-filters">
        <label class="field">{{i18n:debug.col_job}}
          <select id="maintJob"><option value="">{{i18n:debug.all_jobs}}</option></select>
        </label>
        <label class="field">{{i18n:debug.scope}}
          <select id="maintScope">
            <option value="batch">{{i18n:debug.scope_batch}}</option>
            <option value="all">{{i18n:debug.scope_all}}</option>
          </select>
        </label>
        <label class="field">{{i18n:analytics.col_user}}
          <select id="maintUser"><option value="">{{i18n:debug.all_users}}</option></select>
        </label>
        <button type="button" id="maintRun">{{i18n:debug.run_now}}</button>
      </div>
      <div class="dbg-run" id="maintRunState"></div>
    </section>
"""

    _HELPERS = r"""
function dbgDash(value) { return value === null || value === undefined || value === "" ? "-" : String(value); }

function dbgSeconds(from, to) {
  if (!from || !to) return null;
  const a = Date.parse(String(from).replace(" ", "T") + (String(from).endsWith("Z") ? "" : "Z"));
  const b = Date.parse(String(to).replace(" ", "T") + (String(to).endsWith("Z") ? "" : "Z"));
  if (isNaN(a) || isNaN(b)) return null;
  return Math.max(0, (b - a) / 1000);
}

function dbgDuration(seconds) {
  if (seconds === null) return "-";
  if (seconds < 60) return (seconds < 10 ? seconds.toFixed(1) : Math.round(seconds)) + " s";
  const m = Math.floor(seconds / 60), s = Math.round(seconds % 60);
  if (m < 60) return m + " min " + s + " s";
  return Math.floor(m / 60) + " h " + (m % 60) + " min";
}

function dbgStatusText(status) {
  const key = "protocols.status_" + String(status || "").trim();
  const text = tr(key);
  return text === key ? String(status || "").replace(/_/g, " ") : text;
}

function dbgStatusBadge(status) {
  const s = status || "-";
  const cls = s === "done" ? "ok" : (s === "running" ? "run" : (s === "done_with_warnings" ? "warn" : (s === "failed" ? "err" : "")));
  return '<span class="dbg-badge ' + cls + '">' + escapeHtml(s === "-" ? s : dbgStatusText(s)) + '</span>';
}
"""

    _SCRIPT = r"""
const MAINT_POLL_MS = 2000;
let maintTimer = null;
let offlineStateTimer = null;""" + _HELPERS + r"""

// --- Offline Simulation: saved on change ---

function showOfflineState(text, error) {
  const el = document.getElementById("offlineState");
  el.textContent = text;
  el.className = error ? "dbg-state err" : "dbg-state";
  clearTimeout(offlineStateTimer);
  if (text && !error) offlineStateTimer = setTimeout(() => { el.textContent = ""; }, 5000);
}

function renderOffline(enabled) {
  document.getElementById("offlineToggle").checked = !!enabled;
  document.getElementById("offlineLabel").textContent = enabled ? tr("debug.offline_on") : tr("debug.offline_off");
}

async function loadOffline() {
  const toggle = document.getElementById("offlineToggle");
  try {
    const data = await apiFetch("/api/cluster/debug/offline-simulate");
    renderOffline(data.enabled);
    toggle.disabled = false;
  } catch (err) {
    if (err.message !== "Unauthorized") showOfflineState(tr("common.load_failed", { err: err.message }), true);
  }
}

async function saveOffline() {
  const toggle = document.getElementById("offlineToggle");
  toggle.disabled = true;
  try {
    const data = await apiFetch("/api/cluster/debug/offline-simulate", { method: "PUT", body: JSON.stringify({ enabled: toggle.checked }) });
    renderOffline(data.enabled);
    showOfflineState(data.enabled ? tr("debug.offline_saved_on") : tr("debug.offline_saved_off"), false);
  } catch (err) {
    if (err.message !== "Unauthorized") showOfflineState(tr("common.save_failed", { err: err.message }), true);
    loadOffline();
  } finally {
    toggle.disabled = false;
  }
}

document.getElementById("offlineToggle").addEventListener("change", saveOffline);

// --- Maintenance ---

function maintDetailLabel(key) {
  const label = tr("debug.detail_" + key);
  return label === "debug.detail_" + key ? key.replace(/_/g, " ") : label;
}

function maintJobName(name) {
  const label = tr("debug.job_" + name);
  return label === "debug.job_" + name ? name : label;
}

function maintCounts(status) {
  // done / waiting per job, from the counts the former hub management's "maintenance status" shows
  status = status || {};
  if (status.error) return { done: "-", waiting: "-", details: status.error };
  const details = Object.keys(status).map(k => maintDetailLabel(k) + ": " + dbgDash(status[k])).join(" \u00b7 ");
  if ("summarized" in status) {
    const waiting = (status.missing || 0) + (status.stale || 0) + (status.without_vector || 0);
    return { done: dbgDash(status.summarized), waiting: String(waiting), details: details };
  }
  if ("stale" in status) {
    const volumes = status.volumes || 0;
    return { done: String(Math.max(0, volumes - (status.stale || 0))), waiting: String(status.stale || 0), details: details };
  }
  if ("kinds" in status) {
    return { done: dbgDash(status.removed), waiting: dbgDash(status.kinds), details: details };
  }
  return { done: "-", waiting: "-", details: details };
}

function fillDbgSelect(select, values, allLabel) {
  const current = select.value;
  select.innerHTML = ['<option value="">' + escapeHtml(allLabel) + '</option>']
    .concat(values.map(v => '<option value="' + escapeHtml(v) + '">' + escapeHtml(v) + '</option>')).join("");
  if ([...select.options].some(o => o.value === current)) select.value = current;
}

function renderMaintenance(data) {
  const w = data.window || {};
  let windowText = tr("debug.window_nightly", { start: dbgDash(w.start), end: dbgDash(w.end), batch: dbgDash(w.batch) }) + " ";
  windowText += w.interval_minutes > 0
    ? tr("debug.window_day", { interval: w.interval_minutes, batch: dbgDash(w.small_batch) })
    : tr("debug.window_no_day");
  document.getElementById("maintWindow").textContent = windowText;

  const jobs = data.jobs || [];
  const body = document.querySelector("#maintJobs tbody");
  body.innerHTML = jobs.length ? jobs.map(j => {
    const c = maintCounts(j.status);
    return "<tr><td>" + escapeHtml(maintJobName(j.name)) + "</td><td>" + escapeHtml(c.done) + "</td><td>" + escapeHtml(c.waiting) +
      '</td><td class="muted">' + escapeHtml(c.details) + "</td></tr>";
  }).join("") : '<tr><td colspan="4" class="dbg-empty">' + escapeHtml(tr("debug.no_jobs")) + '</td></tr>';
  fillDbgSelect(document.getElementById("maintJob"), jobs.map(j => j.name), tr("debug.all_jobs"));
  [...document.getElementById("maintJob").options].forEach(o => { if (o.value) o.textContent = maintJobName(o.value); });
  fillDbgSelect(document.getElementById("maintUser"), data.users || [], tr("debug.all_users"));
  renderMaintenanceRun(data.run || {});
}

function renderMaintenanceRun(run) {
  const el = document.getElementById("maintRunState");
  const button = document.getElementById("maintRun");
  button.disabled = !!run.running;
  const req = run.request || {};
  const what = [req.job ? tr("debug.job_named", { job: maintJobName(req.job) }) : tr("debug.all_jobs_lower"), req.all ? tr("debug.all_waiting") : tr("debug.one_night_batch"),
                req.user ? tr("debug.user_named", { user: req.user }) : tr("debug.all_users_lower")].join(", ");
  if (run.running) {
    el.innerHTML = '<span class="dbg-badge run">' + escapeHtml(tr("debug.run_running")) + '</span> ' + escapeHtml(tr("debug.run_started", { time: dbgDash(run.started_at), what: what }));
  } else if (run.started_at) {
    const badge = run.error ? '<span class="dbg-badge err">' + escapeHtml(tr("debug.run_failed")) + '</span>'
      : (run.completed === false ? '<span class="dbg-badge warn">' + escapeHtml(tr("debug.run_stopped")) + '</span>' : '<span class="dbg-badge ok">' + escapeHtml(tr("debug.run_finished")) + '</span>');
    let text = badge + " " + escapeHtml(tr("debug.last_manual_run", { time: dbgDash(run.finished_at), what: what, duration: dbgDuration(dbgSeconds(run.started_at, run.finished_at)) }));
    if (run.error) text += ': <span style="color:#f87171">' + escapeHtml(run.error) + "</span>";
    const changes = [];
    for (const name of Object.keys(run.after || {})) {
      const b = maintCounts((run.before || {})[name]), a = maintCounts(run.after[name]);
      changes.push(escapeHtml(tr("debug.waiting_change", { name: name, before: b.waiting, after: a.waiting })));
    }
    if (changes.length) text += '<div class="muted">' + changes.join(" \u00b7 ") + "</div>";
    el.innerHTML = text;
  } else {
    el.innerHTML = '<span class="muted">' + escapeHtml(tr("debug.no_manual_run")) + '</span>';
  }
  if (run.running && !maintTimer) maintTimer = setInterval(loadMaintenance, MAINT_POLL_MS);
  if (!run.running && maintTimer) { clearInterval(maintTimer); maintTimer = null; }
  maintWasRunning = !!run.running;
}

async function loadMaintenance() {
  try {
    const data = await apiFetch("/api/cluster/debug/maintenance");
    showApp();
    renderMaintenance(data);
  } catch (err) {
    if (err.message !== "Unauthorized") {
      const el = document.getElementById("maintState");
      el.textContent = tr("protocols.load_failed", { err: err.message });
      el.className = "dbg-state err";
    }
  }
}

async function runMaintenance() {
  const button = document.getElementById("maintRun");
  const state = document.getElementById("maintState");
  button.disabled = true;
  state.textContent = "";
  state.className = "dbg-state";
  const body = {
    job: document.getElementById("maintJob").value || null,
    all: document.getElementById("maintScope").value === "all",
    user: document.getElementById("maintUser").value || null,
  };
  try {
    const data = await apiFetch("/api/cluster/debug/maintenance/run", { method: "POST", body: JSON.stringify(body) });
    renderMaintenanceRun(data.run || { running: true });
    loadMaintenance();
  } catch (err) {
    if (err.message !== "Unauthorized") {
      state.textContent = err.message;
      state.className = "dbg-state err";
    }
    loadMaintenance();
  }
}

document.getElementById("maintRun").addEventListener("click", runMaintenance);


window.onHubLogin = () => { loadOffline(); loadMaintenance(); };
"""

    def __init__(self, shell: HubShell | None = None) -> None:
        self._shell = shell or HubShell()

    def render(self, cluster_name: str = "", lang: str = "en") -> str:
        return self._shell.render(
            active="debug",
            title="Debug",
            title_key="nav.debug",
            cluster_name=cluster_name,
            lang=lang,
            content=self._CONTENT,
            styles=self._STYLES,
            script=self._SCRIPT,
        )
