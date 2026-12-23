from __future__ import annotations

from .hub_shell import HubShell


class DebugPage:
    """Renders the Hub Management Debug sub-site (/debug): the debug commands of the old hub management tool.
    Offline Simulation (the former hub management's "offline simulate"), Maintenance ("maintenance status" and "maintenance run")
    and Protocols ("protocol list", "protocol show" and "protocol tools")."""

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
      <div class="dbg-head"><h2>Offline Simulation</h2><span class="dbg-state" id="offlineState"></span></div>
      <p class="dbg-hint">The hub acts as if there were no internet, to test the offline fallbacks (web search, Wikipedia, maps, rates, public links). The LAN still works. Saves on change, no restart needed.</p>
      <label class="dbg-switch">
        <input type="checkbox" id="offlineToggle" disabled>
        <span class="track"></span>
        <span id="offlineLabel">Simulated offline</span>
      </label>
    </section>

    <section id="debugMaintenance">
      <div class="dbg-head"><h2>Maintenance</h2><span class="dbg-state" id="maintState"></span></div>
      <p class="dbg-hint" id="maintWindow">Loading...</p>
      <table class="dbg-table" id="maintJobs">
        <thead><tr><th>Job</th><th>Done</th><th>Waiting</th><th>Details</th></tr></thead>
        <tbody><tr><td colspan="4" class="dbg-empty">Loading...</td></tr></tbody>
      </table>
      <div class="dbg-filters">
        <label class="field">Job
          <select id="maintJob"><option value="">All jobs</option></select>
        </label>
        <label class="field">Scope
          <select id="maintScope">
            <option value="batch">One night's batch</option>
            <option value="all">All waiting</option>
          </select>
        </label>
        <label class="field">User
          <select id="maintUser"><option value="">All users</option></select>
        </label>
        <button type="button" id="maintRun">Run now</button>
      </div>
      <div class="dbg-run" id="maintRunState"></div>
    </section>

    <section id="debugProtocols">
      <div class="dbg-head"><h2>Protocols</h2><span class="dbg-state" id="protoState"></span></div>
      <p class="dbg-hint">The decision traces of the agent jobs and the task and companion passes of about the last day.</p>
      <div class="tabs dbg-tabs">
        <button type="button" class="active" id="protoTabRecent">Recent Protocols</button>
        <button type="button" id="protoTabTools">Tool Stats</button>
        <button type="button" class="secondary" id="protoRefresh" style="margin-left:auto">Refresh</button>
      </div>
      <div id="protoRecent">
        <div class="dbg-filters">
          <label class="field">Show
            <select id="protoLimit">
              <option value="20">20 newest</option>
              <option value="50" selected>50 newest</option>
              <option value="100">100 newest</option>
              <option value="200">200 newest</option>
            </select>
          </label>
        </div>
        <table class="dbg-table" id="protoTable">
          <thead><tr><th>ID</th><th>Created (UTC)</th><th>Kind</th><th>Status</th><th>Duration</th><th class="num">Lines</th><th class="num">Tools</th><th class="num">Failed</th><th>Name</th></tr></thead>
          <tbody><tr><td colspan="9" class="dbg-empty">Loading...</td></tr></tbody>
        </table>
        <div class="dbg-detail hidden" id="protoDetail"></div>
      </div>
      <div id="protoTools" class="hidden">
        <table class="dbg-table" id="protoToolsTable">
          <thead><tr><th>Tool</th><th class="num">Calls</th><th class="num">Failed</th><th class="num">Fail %</th><th class="num">Avg ms</th><th class="num">Max ms</th><th>Last error</th></tr></thead>
          <tbody><tr><td colspan="7" class="dbg-empty">Loading...</td></tr></tbody>
        </table>
      </div>
    </section>
"""

    _SCRIPT = r"""
const MAINT_POLL_MS = 2000;
let maintTimer = null;
let protoSelected = null;
let protoDetailData = null;
let protoFull = false;
let offlineStateTimer = null;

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

function dbgStatusBadge(status) {
  const s = status || "-";
  const cls = s === "done" ? "ok" : (s === "running" ? "run" : (s === "done_with_warnings" ? "warn" : (s === "failed" ? "err" : "")));
  return '<span class="dbg-badge ' + cls + '">' + escapeHtml(s.replace(/_/g, " ")) + '</span>';
}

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
  document.getElementById("offlineLabel").textContent = enabled ? "Simulated offline: on" : "Simulated offline: off";
}

async function loadOffline() {
  const toggle = document.getElementById("offlineToggle");
  try {
    const data = await apiFetch("/api/cluster/debug/offline-simulate");
    renderOffline(data.enabled);
    toggle.disabled = false;
  } catch (err) {
    if (err.message !== "Unauthorized") showOfflineState("Could not load: " + err.message, true);
  }
}

async function saveOffline() {
  const toggle = document.getElementById("offlineToggle");
  toggle.disabled = true;
  try {
    const data = await apiFetch("/api/cluster/debug/offline-simulate", { method: "PUT", body: JSON.stringify({ enabled: toggle.checked }) });
    renderOffline(data.enabled);
    showOfflineState(data.enabled ? "Saved \u2014 simulated offline is on, the hub picks this up within seconds"
                                  : "Saved \u2014 simulated offline is off, the hub probes the internet again", false);
  } catch (err) {
    if (err.message !== "Unauthorized") showOfflineState("Could not save: " + err.message, true);
    loadOffline();
  } finally {
    toggle.disabled = false;
  }
}

document.getElementById("offlineToggle").addEventListener("change", saveOffline);

// --- Maintenance ---

function maintCounts(status) {
  // done / waiting per job, from the counts the former hub management's "maintenance status" shows
  status = status || {};
  if (status.error) return { done: "-", waiting: "-", details: status.error };
  const details = Object.keys(status).map(k => k.replace(/_/g, " ") + ": " + dbgDash(status[k])).join(" \u00b7 ");
  if ("summarized" in status) {
    const waiting = (status.missing || 0) + (status.stale || 0) + (status.without_vector || 0);
    return { done: dbgDash(status.summarized), waiting: String(waiting), details: details };
  }
  if ("stale" in status) {
    const volumes = status.volumes || 0;
    return { done: String(Math.max(0, volumes - (status.stale || 0))), waiting: String(status.stale || 0), details: details };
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
  let windowText = "Nightly window " + dbgDash(w.start) + "\u2013" + dbgDash(w.end) + " (each user's timezone), at most " +
    dbgDash(w.batch) + " items per job and user and night. ";
  windowText += w.interval_minutes > 0
    ? "During the day every " + w.interval_minutes + " min, at most " + dbgDash(w.small_batch) + " items per job and user."
    : "No runs during the day.";
  document.getElementById("maintWindow").textContent = windowText;

  const jobs = data.jobs || [];
  const body = document.querySelector("#maintJobs tbody");
  body.innerHTML = jobs.length ? jobs.map(j => {
    const c = maintCounts(j.status);
    return "<tr><td>" + escapeHtml(j.name) + "</td><td>" + escapeHtml(c.done) + "</td><td>" + escapeHtml(c.waiting) +
      '</td><td class="muted">' + escapeHtml(c.details) + "</td></tr>";
  }).join("") : '<tr><td colspan="4" class="dbg-empty">No maintenance jobs</td></tr>';
  fillDbgSelect(document.getElementById("maintJob"), jobs.map(j => j.name), "All jobs");
  fillDbgSelect(document.getElementById("maintUser"), data.users || [], "All users");
  renderMaintenanceRun(data.run || {});
}

function renderMaintenanceRun(run) {
  const el = document.getElementById("maintRunState");
  const button = document.getElementById("maintRun");
  button.disabled = !!run.running;
  const req = run.request || {};
  const what = [req.job ? "job " + req.job : "all jobs", req.all ? "all waiting" : "one night's batch",
                req.user ? "user " + req.user : "all users"].join(", ");
  if (run.running) {
    el.innerHTML = '<span class="dbg-badge run">running</span> Maintenance run started ' + escapeHtml(dbgDash(run.started_at)) +
      " UTC (" + escapeHtml(what) + "). It waits while a reply is being made.";
  } else if (run.started_at) {
    const badge = run.error ? '<span class="dbg-badge err">failed</span>'
      : (run.completed === false ? '<span class="dbg-badge warn">stopped</span>' : '<span class="dbg-badge ok">finished</span>');
    let text = badge + " Last manual run " + escapeHtml(dbgDash(run.finished_at)) + " UTC (" + escapeHtml(what) + ", took " +
      escapeHtml(dbgDuration(dbgSeconds(run.started_at, run.finished_at))) + ")";
    if (run.error) text += ': <span style="color:#f87171">' + escapeHtml(run.error) + "</span>";
    const changes = [];
    for (const name of Object.keys(run.after || {})) {
      const b = maintCounts((run.before || {})[name]), a = maintCounts(run.after[name]);
      changes.push(escapeHtml(name) + " waiting " + escapeHtml(b.waiting) + " \u2192 " + escapeHtml(a.waiting));
    }
    if (changes.length) text += '<div class="muted">' + changes.join(" \u00b7 ") + "</div>";
    el.innerHTML = text;
  } else {
    el.innerHTML = '<span class="muted">No manual run since the hub started.</span>';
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
      el.textContent = "Could not load: " + err.message;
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

// --- Protocols ---

function showProtoTab(tools) {
  document.getElementById("protoTabRecent").classList.toggle("active", !tools);
  document.getElementById("protoTabTools").classList.toggle("active", tools);
  document.getElementById("protoRecent").classList.toggle("hidden", tools);
  document.getElementById("protoTools").classList.toggle("hidden", !tools);
  if (tools) loadProtocolTools(); else loadProtocols();
}

async function loadProtocols() {
  const body = document.querySelector("#protoTable tbody");
  try {
    const data = await apiFetch("/api/cluster/debug/protocols?limit=" + encodeURIComponent(document.getElementById("protoLimit").value));
    showApp();
    const rows = data.protocols || [];
    body.innerHTML = rows.length ? rows.map(r =>
      '<tr class="clickable' + (r.id === protoSelected ? " selected" : "") + '" data-id="' + r.id + '">' +
      "<td>" + r.id + "</td><td>" + escapeHtml(dbgDash(r.created_at)) + "</td><td>" + escapeHtml(dbgDash(r.kind)) + "</td>" +
      "<td>" + dbgStatusBadge(r.status) + "</td><td>" + escapeHtml(dbgDuration(dbgSeconds(r.created_at, r.finished_at))) + "</td>" +
      '<td class="num">' + dbgDash(r.lines) + '</td><td class="num">' + dbgDash(r.tool_calls) + '</td><td class="num"' +
      (r.failed_calls ? ' style="color:#f87171"' : "") + ">" + dbgDash(r.failed_calls) + "</td><td>" + escapeHtml(dbgDash(r.name)) + "</td></tr>"
    ).join("") : '<tr><td colspan="9" class="dbg-empty">No protocols</td></tr>';
  } catch (err) {
    if (err.message !== "Unauthorized") body.innerHTML = '<tr><td colspan="9" class="dbg-empty">Could not load: ' + escapeHtml(err.message) + "</td></tr>";
  }
}

async function loadProtocolTools() {
  const body = document.querySelector("#protoToolsTable tbody");
  try {
    const data = await apiFetch("/api/cluster/debug/protocols/tools");
    showApp();
    const rows = data.tools || [];
    body.innerHTML = rows.length ? rows.map(r => {
      const pct = r.calls ? Math.floor(100 * (r.failed || 0) / r.calls) : 0;
      return "<tr><td>" + escapeHtml(dbgDash(r.tool)) + '</td><td class="num">' + dbgDash(r.calls) + '</td><td class="num"' +
        (r.failed ? ' style="color:#f87171"' : "") + ">" + dbgDash(r.failed) + '</td><td class="num">' + pct + '%</td><td class="num">' +
        dbgDash(r.avg_ms || 0) + '</td><td class="num">' + dbgDash(r.max_ms || 0) + "</td><td>" + escapeHtml(dbgDash(r.last_error)) + "</td></tr>";
    }).join("") : '<tr><td colspan="7" class="dbg-empty">No tool calls</td></tr>';
  } catch (err) {
    if (err.message !== "Unauthorized") body.innerHTML = '<tr><td colspan="7" class="dbg-empty">Could not load: ' + escapeHtml(err.message) + "</td></tr>";
  }
}

function dbgText(text) {
  return '<div class="dbg-text-wrap"><button type="button" class="secondary copy-log-btn" data-copy-log>Copy</button>' +
    '<pre class="dbg-text' + (protoFull ? "" : " clipped") + '">' + escapeHtml(String(text)) + "</pre></div>";
}

function dbgPlanItems(plan) {
  if (!plan) return '<div class="dbg-empty">No plan</div>';
  // the plan as the former hub management's "protocol show" prints it: revision and name, then the tasks per step
  const outputs = (protoDetailData && protoDetailData.outputs) || {};
  if (!Array.isArray(plan.steps)) return dbgText(JSON.stringify(plan, null, 2));
  let html = "<div><strong>Plan revision " + escapeHtml(dbgDash(plan.revision)) + ": " + escapeHtml(dbgDash(plan.name)) + "</strong></div>";
  plan.steps.forEach((step, i) => {
    for (const task of (Array.isArray(step) ? step : [step])) {
      const t = task && typeof task === "object" ? task : { prompt: String(task) };
      const ref = (t.out || {}).prompt;
      const prompt = t.prompt || (ref && outputs[ref] ? outputs[ref].text : "");
      html += '<div class="dbg-out dbg-mono"><span class="dbg-kv">step ' + (i + 1) + "</span> " + escapeHtml(dbgDash(t.task)) +
        " " + escapeHtml(dbgDash(t.role)) + (prompt ? dbgText(prompt) : "") + "</div>";
    }
  });
  return html;
}

function renderProtocolDetail() {
  const p = protoDetailData;
  const el = document.getElementById("protoDetail");
  if (!p) { el.classList.add("hidden"); return; }
  el.classList.remove("hidden");
  const outputs = p.outputs || {};
  const calls = {};
  for (const c of p.tool_calls || []) calls[c.call] = c;

  let html = '<div class="dbg-detail-head"><h3>Protocol ' + p.id + " (" + escapeHtml(dbgDash(p.kind)) + ", " +
    escapeHtml(dbgDash(p.status).replace(/_/g, " ")) + ')</h3><div class="dbg-row">' +
    '<label class="check"><input type="checkbox" id="protoFull"' + (protoFull ? " checked" : "") + "> Show long texts in full</label>" +
    '<button type="button" class="secondary" id="protoClose">Close</button></div></div>' +
    '<div class="muted dbg-mono">conversation ' + escapeHtml(dbgDash(p.conversation_id)) + " \u00b7 message " + escapeHtml(dbgDash(p.message_id)) +
    " \u00b7 job " + escapeHtml(dbgDash(p.job_id)) + " \u00b7 created " + escapeHtml(dbgDash(p.created_at)) + " UTC \u00b7 finished " +
    escapeHtml(dbgDash(p.finished_at)) + " UTC \u00b7 " + escapeHtml(dbgDuration(dbgSeconds(p.created_at, p.finished_at))) + "</div>";

  html += "<h4>Plan</h4>" + dbgPlanItems(p.plan);

  html += "<h4>Lines</h4>";
  const lines = p.lines || [];
  if (!lines.length) {
    html += '<div class="dbg-empty">No lines</div>';
  } else {
    html += '<table class="dbg-table dbg-mono"><thead><tr><th>Time (UTC)</th><th>Step</th><th>Task</th><th>Agent</th><th>Action</th><th>Details</th></tr></thead><tbody>';
    for (const line of lines) {
      const data = Object.assign({}, line.data || {});
      const refs = data.out || {};
      delete data.out;
      const worker = line.agent !== "controller";
      const agent = worker ? (line.agent || "") + " " + String(line.agent_id || "").slice(-8) : "controller";
      const failed = line.ok === false || line.action === "failed" || line.action === "timed_out" || data.status === "failed";
      const ok = line.ok === true ? " \u2713" : (line.ok === false ? " \u2717" : "");
      let details = Object.keys(data).map(k => '<span class="dbg-kv">' + escapeHtml(k) + "=</span>" + escapeHtml(dbgDash(data[k]))).join("  ");
      const call = line.action === "tool_call" ? calls[data.call] : null;
      if (call && call.args) {
        let args = call.args;
        try { args = JSON.parse(call.args); } catch (_) {}
        if (args && typeof args === "object" && !Array.isArray(args)) {
          for (const k of Object.keys(args)) details += '<div class="dbg-out"><span class="dbg-kv">' + escapeHtml(k) + ":</span>" + dbgText(typeof args[k] === "string" ? args[k] : JSON.stringify(args[k], null, 2)) + "</div>";
        } else {
          details += '<div class="dbg-out">' + dbgText(typeof args === "string" ? args : JSON.stringify(args, null, 2)) + "</div>";
        }
      }
      for (const k of Object.keys(refs)) {
        const out = outputs[refs[k]];
        details += '<div class="dbg-out"><span class="dbg-kv">' + escapeHtml(k) + ":</span>" + dbgText(out ? out.text : "(" + refs[k] + " missing)") + "</div>";
      }
      html += '<tr class="' + (failed ? "dbg-line-failed" : "") + '"><td>' + escapeHtml(String(line.at || "").slice(11, 23)) + "</td><td>" +
        escapeHtml(dbgDash(line.step)) + "</td><td>" + escapeHtml(dbgDash(line.task)) + '</td><td class="' + (worker ? "dbg-worker" : "") + '">' +
        escapeHtml(agent + ok) + "</td><td>" + escapeHtml(dbgDash(line.action)) + "</td><td>" + (details || "-") + "</td></tr>";
    }
    html += "</tbody></table>";
  }

  html += "<h4>Tool calls</h4>";
  const toolCalls = p.tool_calls || [];
  if (!toolCalls.length) {
    html += '<div class="dbg-empty">No tool calls</div>';
  } else {
    html += '<table class="dbg-table dbg-mono"><thead><tr><th>Call</th><th>Time (UTC)</th><th>Tool</th><th>OK</th><th class="num">ms</th><th>Arguments</th><th>Error</th></tr></thead><tbody>';
    for (const c of toolCalls) {
      html += '<tr class="' + (c.ok ? "" : "dbg-line-failed") + '"><td>' + dbgDash(c.call) + "</td><td>" + escapeHtml(String(c.at || "").slice(11, 23)) +
        "</td><td>" + escapeHtml(dbgDash(c.tool)) + "</td><td>" + (c.ok ? "\u2713" : "\u2717") + '</td><td class="num">' + dbgDash(c.duration_ms) +
        "</td><td>" + (c.args ? dbgText(c.args) : "-") + "</td><td>" + escapeHtml(dbgDash(c.error)) + "</td></tr>";
    }
    html += "</tbody></table>";
  }

  const refs = Object.keys(outputs);
  html += "<h4>Outputs</h4>";
  if (!refs.length) {
    html += '<div class="dbg-empty">No outputs</div>';
  } else {
    for (const ref of refs) {
      html += '<div class="dbg-out dbg-mono"><span class="dbg-kv">' + escapeHtml(ref) + " (" + escapeHtml(dbgDash(outputs[ref].kind)) + "):</span>" +
        dbgText(outputs[ref].text) + "</div>";
    }
  }
  el.innerHTML = html;
  document.getElementById("protoFull").addEventListener("change", e => { protoFull = e.target.checked; renderProtocolDetail(); });
  document.getElementById("protoClose").addEventListener("click", () => {
    protoSelected = null;
    protoDetailData = null;
    renderProtocolDetail();
    loadProtocols();
  });
}

async function openProtocol(id) {
  const state = document.getElementById("protoState");
  state.textContent = "";
  try {
    protoDetailData = await apiFetch("/api/cluster/debug/protocols/" + encodeURIComponent(id));
    protoSelected = id;
    renderProtocolDetail();
    document.querySelectorAll("#protoTable tbody tr").forEach(tr => tr.classList.toggle("selected", Number(tr.dataset.id) === id));
    document.getElementById("protoDetail").scrollIntoView({ behavior: "smooth", block: "nearest" });
  } catch (err) {
    if (err.message !== "Unauthorized") { state.textContent = "Could not load protocol " + id + ": " + err.message; state.className = "dbg-state err"; }
  }
}

document.querySelector("#protoTable tbody").addEventListener("click", e => {
  const tr = e.target.closest("tr[data-id]");
  if (tr) openProtocol(Number(tr.dataset.id));
});
document.getElementById("protoTabRecent").addEventListener("click", () => showProtoTab(false));
document.getElementById("protoTabTools").addEventListener("click", () => showProtoTab(true));
document.getElementById("protoLimit").addEventListener("change", loadProtocols);
document.getElementById("protoRefresh").addEventListener("click", () => {
  if (document.getElementById("protoTools").classList.contains("hidden")) {
    loadProtocols();
    if (protoSelected !== null) openProtocol(protoSelected);
  } else {
    loadProtocolTools();
  }
});

window.onHubLogin = () => { loadOffline(); loadMaintenance(); loadProtocols(); };
"""

    def __init__(self, shell: HubShell | None = None) -> None:
        self._shell = shell or HubShell()

    def render(self, cluster_name: str = "") -> str:
        return self._shell.render(
            active="debug",
            title="Debug",
            cluster_name=cluster_name,
            content=self._CONTENT,
            styles=self._STYLES,
            script=self._SCRIPT,
        )
