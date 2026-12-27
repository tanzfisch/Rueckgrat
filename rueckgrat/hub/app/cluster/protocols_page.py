from __future__ import annotations

from .debug_page import DebugPage
from .hub_shell import HubShell


class ProtocolsPage:
    """Renders the Hub Management Protocols sub-site (/protocols): the agent protocols of the old hub management tool
    ("protocol list", "protocol show" and "protocol tools"), moved out of the Debug sub-site."""

    _CONTENT = r"""    <section id="debugProtocols">
      <div class="dbg-head"><h2>{{i18n:protocols.title}}</h2><span class="dbg-state" id="protoState"></span></div>
      <p class="dbg-hint">{{i18n:protocols.hint}}</p>
      <div class="tabs dbg-tabs">
        <button type="button" class="active" id="protoTabRecent">{{i18n:protocols.recent}}</button>
        <button type="button" id="protoTabTools">{{i18n:protocols.tool_stats}}</button>
        <button type="button" class="secondary" id="protoRefresh" style="margin-left:auto">{{i18n:common.refresh}}</button>
      </div>
      <div id="protoRecent">
        <div class="dbg-filters">
          <label class="field">{{i18n:protocols.show}}
            <select id="protoLimit">
              <option value="20">{{i18n:protocols.newest_20}}</option>
              <option value="50" selected>{{i18n:protocols.newest_50}}</option>
              <option value="100">{{i18n:protocols.newest_100}}</option>
              <option value="200">{{i18n:protocols.newest_200}}</option>
            </select>
          </label>
        </div>
        <div class="table-wrap">
        <table class="dbg-table" id="protoTable">
          <thead><tr><th>ID</th><th>{{i18n:protocols.col_created}}</th><th>{{i18n:protocols.col_kind}}</th><th>{{i18n:protocols.col_status}}</th><th>{{i18n:protocols.col_duration}}</th><th class="num">{{i18n:protocols.col_lines}}</th><th class="num">{{i18n:protocols.col_tools}}</th><th class="num">{{i18n:protocols.col_failed}}</th><th>{{i18n:protocols.col_name}}</th></tr></thead>
          <tbody><tr><td colspan="9" class="dbg-empty">{{i18n:common.loading}}</td></tr></tbody>
        </table>
        </div>
        <div class="dbg-detail hidden" id="protoDetail"></div>
      </div>
      <div id="protoTools" class="hidden">
        <div class="table-wrap">
        <table class="dbg-table" id="protoToolsTable">
          <thead><tr><th>{{i18n:protocols.col_tool}}</th><th class="num">{{i18n:analytics.col_calls}}</th><th class="num">{{i18n:protocols.col_failed}}</th><th class="num">{{i18n:protocols.col_fail_pct}}</th><th class="num">{{i18n:protocols.col_avg_ms}}</th><th class="num">{{i18n:protocols.col_max_ms}}</th><th>{{i18n:protocols.col_last_error}}</th></tr></thead>
          <tbody><tr><td colspan="7" class="dbg-empty">{{i18n:common.loading}}</td></tr></tbody>
        </table>
        </div>
      </div>
    </section>
"""

    _SCRIPT = r"""
let protoSelected = null;
let protoDetailData = null;
let protoFull = false;
""" + DebugPage._HELPERS + r"""
// --- Protocols ---

function showProtoTab(tools) {
  document.getElementById("protoTabRecent").classList.toggle("active", !tools);
  document.getElementById("protoTabTools").classList.toggle("active", tools);
  document.getElementById("protoRecent").classList.toggle("hidden", tools);
  document.getElementById("protoTools").classList.toggle("hidden", !tools);
  if (tools) loadProtocolTools(); else loadProtocols();
}

function protoKind(kind) {
  if (!kind) return dbgDash(kind);
  const label = tr("protocols.kind_" + kind);
  return label === "protocols.kind_" + kind ? String(kind) : label;
}

async function loadProtocols() {
  const body = document.querySelector("#protoTable tbody");
  try {
    const data = await apiFetch("/api/cluster/debug/protocols?limit=" + encodeURIComponent(document.getElementById("protoLimit").value));
    showApp();
    const rows = data.protocols || [];
    body.innerHTML = rows.length ? rows.map(r =>
      '<tr class="clickable' + (r.id === protoSelected ? " selected" : "") + '" data-id="' + r.id + '">' +
      "<td>" + r.id + "</td><td>" + escapeHtml(dbgDash(r.created_at)) + "</td><td>" + escapeHtml(protoKind(r.kind)) + "</td>" +
      "<td>" + dbgStatusBadge(r.status) + "</td><td>" + escapeHtml(dbgDuration(dbgSeconds(r.created_at, r.finished_at))) + "</td>" +
      '<td class="num">' + dbgDash(r.lines) + '</td><td class="num">' + dbgDash(r.tool_calls) + '</td><td class="num"' +
      (r.failed_calls ? ' style="color:#f87171"' : "") + ">" + dbgDash(r.failed_calls) + "</td><td>" + escapeHtml(dbgDash(r.name)) + "</td></tr>"
    ).join("") : '<tr><td colspan="9" class="dbg-empty">' + escapeHtml(tr("protocols.empty")) + "</td></tr>";
  } catch (err) {
    if (err.message !== "Unauthorized") body.innerHTML = '<tr><td colspan="9" class="dbg-empty">' + escapeHtml(tr("protocols.load_failed", { err: err.message })) + "</td></tr>";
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
    }).join("") : '<tr><td colspan="7" class="dbg-empty">' + escapeHtml(tr("protocols.no_tool_calls")) + '</td></tr>';
  } catch (err) {
    if (err.message !== "Unauthorized") body.innerHTML = '<tr><td colspan="7" class="dbg-empty">' + escapeHtml(tr("protocols.load_failed", { err: err.message })) + "</td></tr>";
  }
}

function dbgText(text) {
  return '<div class="dbg-text-wrap"><button type="button" class="secondary copy-log-btn" data-copy-log>' + escapeHtml(tr("common.copy")) + '</button>' +
    '<pre class="dbg-text' + (protoFull ? "" : " clipped") + '">' + escapeHtml(String(text)) + "</pre></div>";
}

function dbgPlanItems(plan) {
  if (!plan) return '<div class="dbg-empty">' + escapeHtml(tr("protocols.no_plan")) + '</div>';
  // the plan as the former hub management's "protocol show" prints it: revision and name, then the tasks per step
  const outputs = (protoDetailData && protoDetailData.outputs) || {};
  if (!Array.isArray(plan.steps)) return dbgText(JSON.stringify(plan, null, 2));
  let html = "<div><strong>" + escapeHtml(tr("protocols.plan_revision", { revision: dbgDash(plan.revision), name: dbgDash(plan.name) })) + "</strong></div>";
  plan.steps.forEach((step, i) => {
    for (const task of (Array.isArray(step) ? step : [step])) {
      const t = task && typeof task === "object" ? task : { prompt: String(task) };
      const ref = (t.out || {}).prompt;
      const prompt = t.prompt || (ref && outputs[ref] ? outputs[ref].text : "");
      html += '<div class="dbg-out dbg-mono"><span class="dbg-kv">' + escapeHtml(tr("protocols.step_n", { n: i + 1 })) + "</span> " + escapeHtml(dbgDash(t.task)) +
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

  let html = '<div class="dbg-detail-head"><h3>' + escapeHtml(tr("protocols.protocol_title", { id: p.id, kind: protoKind(p.kind), status: dbgStatusText(p.status) })) + '</h3><div class="dbg-row">' +
    '<label class="check"><input type="checkbox" id="protoFull"' + (protoFull ? " checked" : "") + "> " + escapeHtml(tr("protocols.show_full")) + "</label>" +
    '<button type="button" class="secondary" id="protoClose">' + escapeHtml(tr("protocols.close")) + '</button></div></div>' +
    '<div class="muted dbg-mono">' + escapeHtml(tr("protocols.meta", { conversation: dbgDash(p.conversation_id), message: dbgDash(p.message_id), job: dbgDash(p.job_id), created: dbgDash(p.created_at), finished: dbgDash(p.finished_at) })) + " \u00b7 " +
    escapeHtml(dbgDuration(dbgSeconds(p.created_at, p.finished_at))) + "</div>";

  html += "<h4>" + escapeHtml(tr("protocols.plan")) + "</h4>" + dbgPlanItems(p.plan);

  html += "<h4>" + escapeHtml(tr("protocols.lines")) + "</h4>";
  const lines = p.lines || [];
  if (!lines.length) {
    html += '<div class="dbg-empty">' + escapeHtml(tr("protocols.no_lines")) + '</div>';
  } else {
    html += '<div class="table-wrap"><table class="dbg-table dbg-mono"><thead><tr><th>' + escapeHtml(tr("protocols.col_time_utc")) + '</th><th>' + escapeHtml(tr("protocols.col_step")) + '</th><th>' + escapeHtml(tr("protocols.col_task")) + '</th><th>' + escapeHtml(tr("protocols.col_agent")) + '</th><th>' + escapeHtml(tr("protocols.col_action")) + '</th><th>' + escapeHtml(tr("protocols.col_details")) + '</th></tr></thead><tbody>';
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
        details += '<div class="dbg-out"><span class="dbg-kv">' + escapeHtml(k) + ":</span>" + dbgText(out ? out.text : "(" + tr("protocols.ref_missing", { ref: refs[k] }) + ")") + "</div>";
      }
      html += '<tr class="' + (failed ? "dbg-line-failed" : "") + '"><td>' + escapeHtml(String(line.at || "").slice(11, 23)) + "</td><td>" +
        escapeHtml(dbgDash(line.step)) + "</td><td>" + escapeHtml(dbgDash(line.task)) + '</td><td class="' + (worker ? "dbg-worker" : "") + '">' +
        escapeHtml(agent + ok) + "</td><td>" + escapeHtml(dbgDash(line.action)) + "</td><td>" + (details || "-") + "</td></tr>";
    }
    html += "</tbody></table></div>";
  }

  html += "<h4>" + escapeHtml(tr("protocols.tool_calls")) + "</h4>";
  const toolCalls = p.tool_calls || [];
  if (!toolCalls.length) {
    html += '<div class="dbg-empty">' + escapeHtml(tr("protocols.no_tool_calls")) + '</div>';
  } else {
    html += '<div class="table-wrap"><table class="dbg-table dbg-mono"><thead><tr><th>' + escapeHtml(tr("protocols.col_call")) + '</th><th>' + escapeHtml(tr("protocols.col_time_utc")) + '</th><th>' + escapeHtml(tr("protocols.col_tool")) + '</th><th>' + escapeHtml(tr("protocols.col_ok")) + '</th><th class="num">' + escapeHtml(tr("protocols.col_ms")) + '</th><th>' + escapeHtml(tr("protocols.col_arguments")) + '</th><th>' + escapeHtml(tr("protocols.col_error")) + '</th></tr></thead><tbody>';
    for (const c of toolCalls) {
      html += '<tr class="' + (c.ok ? "" : "dbg-line-failed") + '"><td>' + dbgDash(c.call) + "</td><td>" + escapeHtml(String(c.at || "").slice(11, 23)) +
        "</td><td>" + escapeHtml(dbgDash(c.tool)) + "</td><td>" + (c.ok ? "\u2713" : "\u2717") + '</td><td class="num">' + dbgDash(c.duration_ms) +
        "</td><td>" + (c.args ? dbgText(c.args) : "-") + "</td><td>" + escapeHtml(dbgDash(c.error)) + "</td></tr>";
    }
    html += "</tbody></table></div>";
  }

  const refs = Object.keys(outputs);
  html += "<h4>" + escapeHtml(tr("protocols.outputs")) + "</h4>";
  if (!refs.length) {
    html += '<div class="dbg-empty">' + escapeHtml(tr("protocols.no_outputs")) + '</div>';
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
    if (err.message !== "Unauthorized") { state.textContent = tr("protocols.load_protocol_failed", { id: id, err: err.message }); state.className = "dbg-state err"; }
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


window.onHubLogin = () => { loadProtocols(); };
"""

    def __init__(self, shell: HubShell | None = None) -> None:
        self._shell = shell or HubShell()

    def render(self, cluster_name: str = "", lang: str = "en") -> str:
        return self._shell.render(
            active="protocols",
            title="Protocols",
            title_key="nav.protocols",
            cluster_name=cluster_name,
            lang=lang,
            content=self._CONTENT,
            styles=DebugPage._STYLES,
            script=self._SCRIPT,
        )
