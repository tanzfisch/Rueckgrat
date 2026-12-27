from __future__ import annotations

from .hub_shell import HubShell


class DashboardPage:
    """Renders the Hub Management Dashboard sub-site (live overview of updates, hub, nodes, services and activity)."""

    _STYLES = r"""
  .stat-grid { display: grid; gap: .9rem; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); margin-bottom: 1.25rem; }
  .stat-card {
    background: var(--panel);
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: .95rem 1.1rem;
  }
  .stat-label { color: var(--muted); font-size: .78rem; text-transform: uppercase; letter-spacing: .04em; margin-bottom: .35rem; }
  .stat-value { font-size: 1.45rem; font-weight: 600; font-variant-numeric: tabular-nums; }
  .stat-sub { color: var(--muted); font-size: .82rem; margin-top: .25rem; }
  .stat-sub a, .manage-link { color: var(--accent); text-decoration: none; }
  .stat-sub a:hover, .manage-link:hover { text-decoration: underline; }
  .manage-link { font-size: .8rem; }
  .cap-strip { display: flex; flex-wrap: wrap; gap: .45rem; }
  .cap {
    display: inline-flex;
    align-items: center;
    font-size: .82rem;
    padding: .2rem .65rem;
    border-radius: 999px;
    border: 1px solid var(--border);
    background: var(--panel-alt);
  }
  .cap.off { color: var(--muted); }
  .cap .status-dot { margin-right: .45rem; }
  .dash-node-grid { display: grid; gap: .9rem; grid-template-columns: repeat(2, minmax(0, 1fr)); align-items: start; }
  .dash-node-grid > p { grid-column: 1 / -1; }
  .dash-node { margin-bottom: 0; }
  .clients-table-wrap { overflow-x: auto; }
  table.clients-table td { vertical-align: middle; padding-top: .35rem; padding-bottom: .35rem; }
  table.clients-table td.client-dot { width: 1rem; padding-right: 0; }
  table.clients-table td.client-ident { overflow-wrap: anywhere; }
  table.clients-table td.nowrap { white-space: nowrap; font-variant-numeric: tabular-nums; }
  @media (max-width: 720px) {
    table.clients-table th.client-extra, table.clients-table td.client-extra { display: none; }
  }
  .dash-node .meta-line { margin-bottom: .5rem; }
  table.svc-table { width: 100%; border-collapse: collapse; font-size: .88rem; }
  table.svc-table th {
    text-align: left;
    color: var(--muted);
    font-weight: 500;
    font-size: .78rem;
    padding: .35rem .5rem;
    border-bottom: 1px solid var(--border);
  }
  table.svc-table td { padding: .45rem .5rem; border-bottom: 1px solid var(--border); vertical-align: top; }
  table.svc-table tr:last-child td { border-bottom: none; }
  .activity-grid { display: grid; gap: .75rem; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); }
  .activity-item { background: var(--panel-alt); border: 1px solid var(--border); border-radius: 8px; padding: .7rem .85rem; }
  .activity-item .stat-value { font-size: 1.2rem; }
  .gpu-live { margin-top: .55rem; display: grid; grid-template-columns: minmax(0, 150px) minmax(0, 1fr) 130px; column-gap: .6rem; row-gap: .35rem; align-items: center; font-size: .82rem; }
  .gpu-live-row { display: contents; }
  .gpu-live-name { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .gpu-bar { height: 7px; border-radius: 4px; background: var(--panel-alt); border: 1px solid var(--border); overflow: hidden; }
  .gpu-bar > span { display: block; height: 100%; background: var(--accent); }
  .gpu-bar > span.hot { background: #f59e0b; }
  .gpu-live-val { text-align: right; white-space: nowrap; font-variant-numeric: tabular-nums; }
  .gpu-live-note { grid-column: 1 / -1; font-size: .78rem; }
  .access-rows { display: grid; grid-template-columns: auto minmax(0, 1fr); column-gap: .6rem; row-gap: .15rem; align-items: baseline; }
  .access-key { color: var(--muted); font-size: .78rem; }
  .access-url { overflow-wrap: anywhere; }
  .llm-live-head { display: flex; gap: 1.5rem; flex-wrap: wrap; margin-bottom: .8rem; }
  .llm-live-chart { margin-top: 1rem; }
  .blocked-senders-card { border-color: #6b4f12; }
  .blocked-badge {
    display: inline-block;
    font-size: .72rem;
    font-weight: 600;
    text-transform: uppercase;
    letter-spacing: .04em;
    padding: .15rem .5rem;
    border-radius: 999px;
    border: 1px solid var(--border);
    background: var(--panel-alt);
  }
  .blocked-badge.email { color: #38bdf8; border-color: #0369a1; }
  .blocked-badge.matrix { color: #a78bfa; border-color: #6d28d9; }
  .blocked-actions { display: flex; gap: .4rem; justify-content: flex-end; white-space: nowrap; }
  .blocked-actions button { padding: .28rem .65rem; font-size: .8rem; }
  .llm-live-chart-title { font-size: .78rem; margin-bottom: .3rem; }
  .llm-live-chart svg { display: block; width: 100%; height: auto; }
  .llm-stats { display: grid; gap: .75rem; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); margin-bottom: 1rem; }
  .llm-stats .activity-item .stat-value { font-size: 1.2rem; }
  table.llm-table { table-layout: fixed; }
  table.llm-table th.num, table.llm-table td.num { text-align: right; font-variant-numeric: tabular-nums; white-space: nowrap; }
  table.llm-table td.model { overflow-wrap: anywhere; }
  table.llm-table th[title] { cursor: help; text-decoration: underline dotted; text-underline-offset: 3px; }
  .llm-live-chart .bar { fill: var(--accent); }
  .llm-live-chart .bar:hover { fill: var(--accent-hover); }
  .llm-live-chart .axis { stroke: var(--border); stroke-width: 1; }
  .llm-live-chart text { fill: var(--muted); font-size: 12px; }
  .llm-live-chart .grid { stroke: var(--border); stroke-width: 1; stroke-dasharray: 3 4; }
  .section-head { display: flex; justify-content: space-between; align-items: baseline; gap: .75rem; flex-wrap: wrap; }
  .section-head h2 { margin-bottom: .9rem; }
  .updates-card { transition: border-color .15s ease, background-color .15s ease; }
  .updates-card.has-updates { border-color: #92681a; background: rgba(245, 158, 11, .07); }
  .updates-card.has-error { border-color: #7f292e; background: rgba(239, 68, 68, .05); }
  .updates-head {
    display: flex; justify-content: space-between; align-items: center;
    gap: .75rem; flex-wrap: wrap; margin-bottom: .75rem;
  }
  .updates-head h2 { margin: 0; display: flex; align-items: center; gap: .2rem; }
  .updates-meta { display: flex; align-items: center; gap: .65rem; flex-wrap: wrap; font-size: .82rem; }
  .updates-meta button { font-size: .8rem; padding: .3rem .7rem; }
  .updates-rows { display: flex; flex-direction: column; }
  .update-row {
    display: flex; justify-content: space-between; align-items: center;
    gap: 1rem; flex-wrap: wrap; padding: .65rem 0;
    border-top: 1px solid var(--border);
  }
  .update-row-info { flex: 1 1 260px; min-width: 0; }
  .update-row-label {
    color: var(--muted); font-size: .76rem; text-transform: uppercase;
    letter-spacing: .04em; margin-bottom: .2rem;
  }
  .update-row-label code { text-transform: none; letter-spacing: 0; font-size: .82rem; }
  .update-row-status { font-size: .9rem; }
  .update-row-status .status-dot { margin-right: .45rem; }
  .update-row-actions { flex: 0 0 auto; display: flex; align-items: center; gap: .5rem; }
  .update-row-actions button { padding: .42rem .9rem; font-size: .86rem; white-space: nowrap; }
  .update-row-actions button:disabled { opacity: .6; cursor: default; }
  .storage-card.has-warning { border-color: #92681a; background: rgba(245, 158, 11, .06); }
  .storage-warn-banner {
    margin-bottom: .75rem; padding: .5rem .75rem; border-radius: 8px;
    border: 1px solid #92681a; background: rgba(245, 158, 11, .12);
    color: #fbbf24; font-size: .86rem;
  }
  table.storage-table th.num, table.storage-table td.num { text-align: right; font-variant-numeric: tabular-nums; white-space: nowrap; }
  .storage-nodes {
    margin-top: .85rem; padding-top: .75rem; border-top: 1px solid var(--border);
    display: grid; grid-template-columns: minmax(0, max-content) minmax(0, 1fr) max-content max-content;
    column-gap: .6rem; row-gap: .45rem; align-items: center; font-size: .84rem;
  }
  .storage-node-row { display: grid; grid-template-columns: subgrid; grid-column: 1 / -1; align-items: center; }
  .storage-node-name { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-weight: 500; max-width: 160px; }
  .storage-node-status { white-space: nowrap; }
  .storage-node-val { text-align: right; white-space: nowrap; font-variant-numeric: tabular-nums; }
  .storage-low-pill {
    display: inline-block; padding: .08rem .45rem; border-radius: 999px;
    font-size: .74rem; border: 1px solid #92681a; color: #fbbf24; background: rgba(245, 158, 11, .15);
  }
  @media (max-width: 900px) {
    .dash-node-grid { grid-template-columns: 1fr; }
  }
  @media (max-width: 720px) {
    .storage-nodes { grid-template-columns: minmax(0, 1fr); row-gap: .6rem; }
    .storage-node-row {
      grid-template-columns: minmax(0, 1fr) auto;
      grid-template-areas: "name status" "bar bar" "val val";
      row-gap: .25rem;
    }
    .storage-node-name { grid-area: name; max-width: none; }
    .storage-node-row > .gpu-bar { grid-area: bar; }
    .storage-node-val { grid-area: val; text-align: left; }
    .storage-node-status { grid-area: status; justify-self: end; }
  }
"""

    _CONTENT = r"""    <div id="dashError" class="msg err hidden"></div>

    <section id="dashUpdates" class="updates-card">
      <div class="updates-head">
        <h2 id="dashUpdatesTitle"><span id="dashUpdatesDot" class="status-dot dot-off"></span><span id="dashUpdatesTitleText">{{i18n:dash.updates}}</span></h2>
        <div class="updates-meta">
          <span id="dashUpdatesChecked" class="muted"></span>
          <button type="button" id="dashCheckUpdates" class="secondary" onclick="checkDashUpdates()">{{i18n:dash.check_updates}}</button>
        </div>
      </div>
      <div class="updates-rows">
        <div class="update-row">
          <div class="update-row-info">
            <div class="update-row-label">{{i18n:dash.stack_label}}</div>
            <div id="dashSourceStatus" class="update-row-status"><span class="muted">{{i18n:dash.loading_update_status}}</span></div>
          </div>
          <div class="update-row-actions">
            <button type="button" id="dashDeployBtn" class="hidden" onclick="deployDashUpdates()">{{i18n:dash.apply_deploy}}</button>
          </div>
        </div>
        <div class="update-row">
          <div class="update-row-info">
            <div class="update-row-label">{{i18n:dash.node_agents}} (<code>rueckgrat-agent</code>)</div>
            <div id="dashAgentStatus" class="update-row-status"><span class="muted">{{i18n:dash.loading_agent_status}}</span></div>
          </div>
          <div class="update-row-actions">
            <button type="button" id="dashUpdateAgentsBtn" class="hidden" onclick="updateDashAgents()">{{i18n:dash.update_all_agents}}</button>
          </div>
        </div>
      </div>
      <div id="dashUpdateActionMsg" class="msg hidden"></div>
    </section>

    <section id="dashBlockedSenders" class="hidden blocked-senders-card">
      <div class="section-head">
        <h2>{{i18n:dash.blocked_senders_title}}</h2>
      </div>
      <p class="muted" style="margin:.15rem 0 .65rem;font-size:.85rem">{{i18n:dash.blocked_senders_desc}}</p>
      <div id="dashBlockedSendersBody" class="clients-table-wrap"></div>
      <div id="dashBlockedSendersMsg" class="msg hidden"></div>
    </section>

    <div id="dashSummary" class="stat-grid">
      <div class="stat-card"><div class="stat-label">{{i18n:dash.hub_status}}</div><div class="stat-value muted">{{i18n:common.loading}}</div></div>
    </div>

    <section id="dashCapabilities">
      <h2>{{i18n:dash.capabilities}}</h2>
      <div id="capStrip" class="cap-strip"><span class="muted">{{i18n:common.loading}}</span></div>
      <div id="dashSimulatedOffline" class="hidden" style="margin-top:.6rem"><span class="cap" style="color:#fbbf24;border-color:#6b4f12" title="{{i18n:dash.sim_offline_title}}"><span class="status-dot dot-warn"></span>{{i18n:dash.sim_offline_banner}}</span></div>
    </section>

    <section id="dashNodes">
      <div class="section-head">
        <h2>{{i18n:dash.paired_nodes}}</h2>
        <a class="manage-link" href="/cluster">{{i18n:dash.manage_in_cluster}}</a>
      </div>
      <div id="dashNodeGrid" class="dash-node-grid"><p class="muted">{{i18n:dash.loading_nodes}}</p></div>
    </section>

    <section id="dashStorage" class="storage-card">
      <div class="section-head">
        <h2>{{i18n:dash.storage}}</h2>
        <a class="manage-link" href="/cluster#advanced">{{i18n:dash.storage_configure}}</a>
      </div>
      <div id="dashStorageBody"><p class="muted">{{i18n:dash.loading_storage}}</p></div>
    </section>

    <section id="dashClients">
      <div class="section-head">
        <h2>{{i18n:dash.clients_online}}</h2>
      </div>
      <div id="dashClientGrid" class="clients-table-wrap"><p class="muted">{{i18n:dash.loading_clients}}</p></div>
    </section>

    <section id="dashLlmTelemetry">
      <h2>{{i18n:dash.live_llm_telemetry}}</h2>
      <div id="dashLlmLive"><p class="muted">{{i18n:dash.loading_llm}}</p></div>
    </section>

    <section id="dashActivity">
      <h2>{{i18n:dash.activity}}</h2>
      <div id="dashActivityGrid" class="activity-grid"><p class="muted">{{i18n:dash.loading_activity}}</p></div>
    </section>
"""

    _SCRIPT = r"""
const CAPABILITY_LABELS = {
  llm: "LLM",
  instruct_llm: "dash.cap_instruct_llm",
  tts: "TTS",
  stt: "STT",
  image: "dash.cap_image",
  decision: "dash.cap_decision",
  embedding: "dash.cap_embedding",
  internet: "dash.cap_internet",
  library: "dash.cap_library",
  offline_map: "dash.cap_map",
};

function capabilityLabel(name) {
  const label = CAPABILITY_LABELS[name] || name;
  return label.indexOf("dash.") === 0 ? tr(label) : label;
}

let dashData = null;
let dashLoading = false;

function fmtGb(v) { return (Number(v) || 0).toFixed(1); }

function liveNumber(v) {
  return (typeof v === "number" && isFinite(v) && v >= 0) ? v : null;
}

function dashNodeRoles(n) {
  const roles = Array.isArray(n.roles) ? n.roles.slice() : [];
  if (n.mode === "hub" && !roles.includes("hub")) roles.unshift("hub");
  return roles;
}

function renderDashRolePills(roles) {
  if (!roles.length) return '<span class="muted" style="font-size:.85rem">' + escapeHtml(tr("nodes.no_services_assigned")) + '</span>';
  return roles.map(r => '<span class="pill"><span class="role-dot" style="background:' + roleColor(r) + '"></span>' + escapeHtml(r) + '</span>').join("");
}

function statCard(label, valueHtml, subHtml) {
  return (
    '<div class="stat-card">' +
      '<div class="stat-label">' + label + '</div>' +
      '<div class="stat-value">' + valueHtml + '</div>' +
      (subHtml ? '<div class="stat-sub">' + subHtml + '</div>' : '') +
    '</div>'
  );
}

let dashUpdatesOverride = null;
let dashUpdatesChecking = false;
let dashDeployRunning = false;
let dashAgentUpdating = false;

function dashNodeError(n) {
  const err = String(n.last_error || "");
  if (!err || !n.last_error_at) return escapeHtml(err);
  const d = new Date(n.last_error_at);
  if (isNaN(d)) return escapeHtml(err);
  return escapeHtml(err) + ' <span class="muted">(' +
    escapeHtml(tr("common.error_at", { time: d.toLocaleString(RG_LANG) })) + ')</span>';
}


function setDashUpdateMsg(text, kind) {
  const el = document.getElementById("dashUpdateActionMsg");
  if (!el) return;
  if (!text) {
    el.textContent = "";
    el.className = "msg hidden";
    return;
  }
  el.textContent = text;
  el.className = "msg" + (kind ? (" " + kind) : "");
}

function dashNodeNames(nodes) {
  return nodes.map(n => escapeHtml(n.hostname || n.node_id)).join(", ");
}

function dashNodeDeployStatus(n) {
  return n.deploy_status || (n.synced ? "Synced" : "Pending");
}

function dashLogsLink(service) {
  return ' <a class="manage-link" href="/logs?service=' + encodeURIComponent(service) + '&since=7d">' + escapeHtml(tr("nodes.view_log")) + '</a>';
}

// Node Agents row. The outdated list comes from the Hub recomputed against the versions the nodes report now.
function renderDashAgentStatus(data, ag) {
  const el = document.getElementById("dashAgentStatus");
  const btn = document.getElementById("dashUpdateAgentsBtn");
  const nodes = Array.isArray(data.nodes) ? data.nodes : [];
  const u = (data && data.updates) || {};
  const offline = !!(u.offline || (ag && ag.status === "offline"));
  if (!nodes.length) {
    if (el) el.innerHTML = '<span class="status-dot dot-off"></span><span class="muted">' + escapeHtml(tr("dash.no_paired_agents")) + '</span>';
    if (btn) btn.classList.add("hidden");
    return { hasUpdate: false, hasError: false, updating: false };
  }
  const latest = ag.latest_agent_version ? nodeAgentVersion(ag.latest_agent_version) : "";
  const outdatedIds = new Set((Array.isArray(ag.outdated_nodes) ? ag.outdated_nodes : []).map(n => n.node_id));
  // Never call a node older when it reports the latest version, whatever the check result says.
  const outdated = nodes.filter(n => outdatedIds.has(n.node_id) && !(latest && nodeAgentVersion(n.agent_version) === latest));
  const queued = nodes.filter(n => n.agent_update_pending);
  // A self-update error on a node whose update is still queued is a transient failure being retried, not a failure.
  const retrying = queued.filter(n => n.agent_update_retrying);
  const waitingBinary = queued.filter(n => n.agent_update_waiting);
  const failed = nodes.filter(n => isSelfUpdateError(n) && !n.agent_update_pending);
  const binariesReady = ag.binaries_downloadable !== false;
  const hasUpdate = outdated.some(n => !n.agent_update_pending) && binariesReady;
  let dot = "dot-off";
  let text = "";
  if (queued.length) {
    const target = nodeAgentVersion(queued[0].agent_update_pending);
    const onTarget = nodes.filter(n => !n.agent_update_pending && nodeAgentVersion(n.agent_version) === target).length;
    dot = "dot-warn";
    text = escapeHtml(tr("dash.agents_updating", { version: target, done: onTarget, total: onTarget + queued.length }));
    if (waitingBinary.length === queued.length) {
      text = escapeHtml(tr("dash.agents_binaries_not_ready", { version: target }));
    } else if (retrying.length) {
      text += ' <span class="muted">&middot; ' + escapeHtml(tr("dash.agents_retrying", { count: retrying.length })) + '</span>';
    } else {
      text += ' <span class="muted">&middot; ' + escapeHtml(tr("dash.agents_waiting")) + " " + dashNodeNames(queued) + '</span>';
    }
  } else if (outdated.length && !binariesReady) {
    dot = "dot-warn";
    text = escapeHtml(tr("dash.agents_binaries_not_ready", { version: latest }));
  } else if (outdated.length) {
    dot = "dot-warn";
    text = escapeHtml(tr("dash.agents_outdated", { count: outdated.length, version: latest })) + " " +
      outdated.map(n => escapeHtml(n.hostname || n.node_id) + " (" + escapeHtml(n.agent_version || "?") + ")").join(", ");
  } else if (ag.status === "error") {
    dot = "dot-err";
    text = escapeHtml(tr("dash.agents_check_failed"));
  } else if (ag.status === "up_to_date" || (ag.status === "update_available" && !outdated.length)) {
    dot = "dot-ok";
    const versions = [...new Set(nodes.map(n => nodeAgentVersion(n.agent_version)).filter(v => v))];
    text = escapeHtml(tr("dash.agents_up_to_date", { version: versions.length === 1 ? versions[0] : (latest || "") }));
  } else if (offline) {
    text = '<span class="muted">' + escapeHtml(tr("dash.checks_paused_offline")) + '</span>';
  } else {
    text = '<span class="muted">' + escapeHtml(tr("dash.agents_not_checked")) + '</span>';
  }
  let hasError = ag.status === "error";
  if (failed.length) {
    dot = "dot-err";
    hasError = true;
    const line = escapeHtml(dashAgentFailureSummary(failed));
    text = queued.length
      ? text + ' <span class="txt-err">&middot; ' + line + '</span>'
      : '<span class="txt-err">' + line + '</span>';
    text = '<span class="status-dot ' + dot + '"></span>' + text + dashLogsLink("agent-update");
    if (el) el.innerHTML = text;
  }
  if (!failed.length && el) el.innerHTML = '<span class="status-dot ' + dot + '"></span>' + text;
  if (btn) {
    btn.classList.remove("secondary");
    if (dashAgentUpdating) {
      btn.classList.remove("hidden");
      btn.disabled = true;
      btn.textContent = tr("dash.queuing");
    } else if (queued.length) {
      const target = nodeAgentVersion(queued[0].agent_update_pending);
      const onTarget = nodes.filter(n => !n.agent_update_pending && nodeAgentVersion(n.agent_version) === target).length;
      btn.classList.remove("hidden");
      btn.classList.add("secondary");
      btn.disabled = true;
      btn.textContent = tr("dash.updating_agents", { done: onTarget, total: onTarget + queued.length });
    } else if (hasUpdate && !offline) {
      btn.classList.remove("hidden");
      btn.disabled = false;
      btn.textContent = tr("dash.update_all_agents");
    } else {
      btn.classList.add("hidden");
    }
  }
  return { hasUpdate: hasUpdate, hasError: hasError, updating: queued.length > 0 };
}

// Short failure summary, e.g. "Download failed (HTTP 404) on 3 nodes"; details stay in Logs.
function dashAgentFailureSummary(failed) {
  const reasons = [...new Set(failed.map(n => {
    const reason = String(n.last_error || "").slice(SELF_UPDATE_ERROR_PREFIX.length).trim();
    const http = reason.match(/\(HTTP (\d+)\)/);
    return http ? "HTTP " + http[1] : "";
  }))];
  const status = reasons.length === 1 && reasons[0] ? " (" + reasons[0] + ")" : "";
  return tr("dash.agents_download_failed", { status: status, count: failed.length });
}

// Stack (Hub & Nodes) row.
function renderDashSourceStatus(data, src) {
  const el = document.getElementById("dashSourceStatus");
  const btn = document.getElementById("dashDeployBtn");
  const nodes = Array.isArray(data.nodes) ? data.nodes : [];
  const status = (src && src.status) || "unknown";
  const statuses = nodes.map(dashNodeDeployStatus);
  const deploying = statuses.filter(s => !["Synced", "Pending", "Failed", "Canceled"].includes(s)).length;
  const pending = statuses.filter(s => s === "Pending").length;
  const failedNodes = nodes.filter(n => dashNodeDeployStatus(n) === "Failed");
  const running = deploying + pending;
  let html = "";
  if (running) {
    const done = statuses.filter(s => s === "Synced").length;
    html = '<span class="status-dot dot-warn"></span>' + escapeHtml(pending && !deploying
      ? tr("dash.stack_queued", { count: pending })
      : tr("dash.stack_deploying", { done: done, total: nodes.length }));
  } else if (failedNodes.length) {
    html = '<span class="status-dot dot-err"></span><span class="txt-err">' +
      escapeHtml(tr("dash.stack_failed")) + " " + dashNodeNames(failedNodes) + '</span>' + dashLogsLink("deploy");
  } else if (status === "update_available") {
    html = '<span class="status-dot dot-warn"></span>' + escapeHtml(tr("dash.stack_changed"));
  } else if (status === "error") {
    const detail = src.error ? (" (" + escapeHtml(src.error) + ")") : "";
    html = '<span class="status-dot dot-err"></span>' + escapeHtml(tr("dash.stack_check_failed")) + detail +
      ' <a href="/cluster">' + escapeHtml(tr("dash.stack_check_source")) + '</a>';
  } else if (status === "up_to_date") {
    let sub = "";
    if (src.deployed_at) {
      const d = new Date(src.deployed_at);
      if (!isNaN(d)) sub = ' <span class="muted">&middot; ' + escapeHtml(tr("dash.stack_last_deployed", { time: d.toLocaleString(RG_LANG) })) + '</span>';
    }
    html = '<span class="status-dot dot-ok"></span>' + escapeHtml(tr("dash.stack_up_to_date")) + sub;
  } else if (status === "local_source") {
    html = '<span class="status-dot dot-off"></span>' + escapeHtml(tr("dash.stack_local_source"));
  } else if (status === "offline") {
    html = '<span class="status-dot dot-off"></span><span class="muted">' + escapeHtml(tr("dash.checks_paused_offline")) + '</span>';
  } else if (status === "checking") {
    html = '<span class="status-dot dot-off"></span><span class="muted">' + escapeHtml(tr("dash.stack_checking")) + '</span>';
  } else {
    html = '<span class="status-dot dot-off"></span><span class="muted">' + escapeHtml(tr("dash.stack_not_compared")) + '</span>';
  }
  if (el) el.innerHTML = html;
  if (btn) {
    btn.classList.remove("secondary");
    if (!nodes.length || status === "error") {
      btn.classList.add("hidden");
    } else if (dashDeployRunning) {
      btn.classList.remove("hidden");
      btn.classList.add("secondary");
      btn.disabled = true;
      btn.textContent = tr("dash.queuing");
    } else if (running) {
      btn.classList.remove("hidden");
      btn.classList.add("secondary");
      btn.disabled = true;
      const done = statuses.filter(s => s === "Synced").length;
      btn.textContent = tr("dash.redeploying", { done: done, total: nodes.length });
    } else if (status === "update_available") {
      btn.classList.remove("hidden");
      btn.disabled = false;
      btn.textContent = tr("dash.apply_deploy");
    } else {
      btn.classList.remove("hidden");
      btn.classList.add("secondary");
      btn.disabled = false;
      btn.textContent = tr("dash.redeploy");
    }
  }
  return {
    hasUpdate: status === "update_available" && !running,
    hasError: status === "error" || (failedNodes.length > 0 && !running),
    updating: running > 0,
  };
}

function renderDashUpdates(data) {
  const box = document.getElementById("dashUpdates");
  const dot = document.getElementById("dashUpdatesDot");
  const titleText = document.getElementById("dashUpdatesTitleText");
  const checked = document.getElementById("dashUpdatesChecked");
  const btn = document.getElementById("dashCheckUpdates");
  if (!box) return;
  let u = data.updates || {};
  if (dashUpdatesOverride && (!u.checked_at || dashUpdatesOverride.checked_at >= u.checked_at)) u = dashUpdatesOverride;
  const src = u.source || {};
  const ag = u.agents || {};
  const srcState = renderDashSourceStatus(data, src);
  const agState = renderDashAgentStatus({ nodes: data.nodes, updates: u }, ag);
  const hasUpdate = srcState.hasUpdate || agState.hasUpdate;
  const hasError = srcState.hasError || agState.hasError;
  const updating = srcState.updating || agState.updating;
  const nodes = Array.isArray(data.nodes) ? data.nodes : [];
  const allGood = !hasUpdate && !hasError && !updating && !u.offline && !dashUpdatesChecking && !u.checking &&
    (src.status === "up_to_date" || src.status === "local_source") &&
    (ag.status === "up_to_date" || (ag.status === "update_available" && !agState.hasUpdate) || !nodes.length);
  box.classList.toggle("has-updates", (hasUpdate || updating) && !hasError);
  box.classList.toggle("has-error", hasError);
  if (dot) {
    dot.className = "status-dot " + (hasError ? "dot-err" : ((hasUpdate || updating) ? "dot-warn" : (allGood ? "dot-ok" : "dot-off")));
  }
  let title = "dash.updates";
  if (hasError) title = "dash.updates_failed";
  else if (updating) title = "dash.updates_in_progress";
  else if (hasUpdate) title = "dash.updates_available";
  else if (allGood) title = "dash.updates_up_to_date";
  if (titleText) titleText.textContent = tr(title);
  let info = "";
  if (u.offline) info = tr("dash.paused_offline");
  else if (dashUpdatesChecking || u.checking) info = tr("dash.checking_updates");
  else if (u.checked_at) {
    const d = new Date(u.checked_at);
    if (!isNaN(d)) info = tr("dash.last_checked", { time: d.toLocaleString(RG_LANG) });
  }
  if (checked) checked.textContent = info;
  if (btn) btn.disabled = dashUpdatesChecking || !!u.offline;
}

async function checkDashUpdates() {
  if (dashUpdatesChecking) return;
  dashUpdatesChecking = true;
  if (dashData) renderDashUpdates(dashData);
  try {
    dashUpdatesOverride = await apiFetch("/api/cluster/updates/check", { method: "POST" });
    setDashUpdateMsg("", "");
  } catch (err) {
    if (err.message !== "Unauthorized") {
      setDashUpdateMsg(tr("dash.check_failed", { err: err.message }), "err");
    }
  } finally {
    dashUpdatesChecking = false;
    if (dashData) renderDashUpdates(dashData);
  }
}

async function deployDashUpdates() {
  if (dashDeployRunning) return;
  dashDeployRunning = true;
  setDashUpdateMsg("", "");
  if (dashData) renderDashUpdates(dashData);
  try {
    const res = await apiFetch("/api/cluster/updates/deploy", { method: "POST" });
    if (!(res.updated_nodes || []).length) setDashUpdateMsg(tr("dash.no_nodes_to_deploy"), "");
    dashUpdatesOverride = null;
  } catch (err) {
    if (err.message !== "Unauthorized") {
      setDashUpdateMsg(tr("dash.deploy_request_failed", { err: err.message }), "err");
    }
  } finally {
    dashDeployRunning = false;
    await loadDashboard();
    if (dashData) renderDashUpdates(dashData);
  }
}

async function updateDashAgents() {
  if (dashAgentUpdating) return;
  if (typeof confirm === "function" && !confirm(tr("dash.confirm_update_agents"))) return;
  dashAgentUpdating = true;
  setDashUpdateMsg("", "");
  if (dashData) renderDashUpdates(dashData);
  try {
    const res = await apiFetch("/api/cluster/agents/update", {
      method: "POST",
      body: JSON.stringify({}),
    });
    if (!(res.nodes || []).length) setDashUpdateMsg(tr("dash.no_agents_to_update"), "");
  } catch (err) {
    if (err.message !== "Unauthorized") {
      setDashUpdateMsg(tr("dash.agent_update_request_failed", { err: err.message }), "err");
    }
  } finally {
    dashAgentUpdating = false;
    await loadDashboard();
    if (dashData) renderDashUpdates(dashData);
  }
}

function renderDashSummary(data) {
  const hub = data.hub || {};
  const cluster = data.cluster || {};
  const status = hub.status || "unknown";
  const dot = status === "ok" ? "dot-ok" : (status === "degraded" ? "dot-warn" : "dot-off");
  const hubSub = hub.version ? escapeHtml(tr("dash.hub_version", { version: hub.version })) : escapeHtml(tr("dash.hub_version_unknown"));
  const deploy = cluster.deploy || {};
  const active = [];
  if (deploy.failed) active.push('<span class="pill err">' + escapeHtml(tr("dash.deploy_failed_count", { count: deploy.failed })) + '</span>');
  if (deploy.deploying) active.push('<span class="pill pending">' + escapeHtml(tr("dash.deploy_deploying_count", { count: deploy.deploying })) + '</span>');
  if (deploy.pending) active.push('<span class="pill pending">' + escapeHtml(tr("dash.deploy_pending_count", { count: deploy.pending })) + '</span>');
  if (deploy.canceled) active.push('<span class="pill">' + escapeHtml(tr("dash.deploy_canceled_count", { count: deploy.canceled })) + '</span>');
  const deployValue = active.length ? active.join(" ") : '<span class="pill ok">' + escapeHtml(tr("dash.deploy_synced")) + '</span>';
  const access = data.access || {};
  const primaryUrl = access.cloudflare_url || access.lan_url || access.chat_url || "";
  const accessVal = access.caddy_enabled
    ? ('<span style="font-size:1rem;word-break:break-all">' + escapeHtml(primaryUrl || tr("dash.https_enabled")) + '</span>')
    : '<span class="muted" style="font-size:1rem">' + escapeHtml(tr("dash.caddy_disabled")) + '</span>';
  // The certificate fingerprint is not shown here; it stays available in Cluster.
  const accessRows = [];
  if (access.caddy_enabled && access.chat_url && access.chat_url !== primaryUrl) {
    accessRows.push([tr("dash.access_hub"), access.chat_url]);
  }
  if (access.caddy_enabled && access.lan_url && access.lan_url !== primaryUrl) {
    accessRows.push([tr("dash.access_lan"), access.lan_url]);
  }
  let accessSubs = "";
  if (accessRows.length) {
    accessSubs = '<div class="access-rows">' + accessRows.map(r =>
      '<span class="access-key">' + escapeHtml(r[0]) + '</span><span class="access-url">' + escapeHtml(r[1]) + '</span>'
    ).join("") + '</div>';
  } else {
    accessSubs = '<a href="/cluster">' + escapeHtml(tr("dash.configure_https")) + '</a>';
  }
  document.getElementById("dashSummary").innerHTML =
    statCard(escapeHtml(tr("dash.hub_status")), '<span class="status-dot ' + dot + '"></span>' + escapeHtml(tr("dash.hub_state_" + (["ok","degraded","unknown"].includes(status) ? status : "unknown"))), hubSub) +
    statCard(escapeHtml(tr("dash.chat_app_https")), accessVal, accessSubs) +
    statCard(escapeHtml(tr("dash.nodes_online")), (cluster.nodes_online || 0) + ' <span class="muted" style="font-size:1rem">/ ' + (cluster.nodes_total || 0) + '</span>', '<a href="/cluster">' + escapeHtml(tr("dash.open_cluster")) + '</a>') +
    statCard(escapeHtml(tr("dash.containers")), (cluster.containers_running || 0) + ' <span class="muted" style="font-size:1rem">/ ' + (cluster.containers_total || 0) + '</span>', escapeHtml(tr("dash.running"))) +
    statCard(escapeHtml(tr("dash.deploy_status")), '<span style="font-size:1rem">' + deployValue + '</span>', '<a href="/cluster">' + escapeHtml(tr("dash.details_in_cluster")) + '</a>');
}

function renderDashCapabilities(hub) {
  const caps = (hub && hub.capabilities) || {};
  const expected = new Set((hub && hub.expected) || []);
  const names = Object.keys(CAPABILITY_LABELS);
  const el = document.getElementById("capStrip");
  if (!hub || hub.available === false) {
    el.innerHTML = '<span class="muted">' + escapeHtml(tr("dash.capabilities_unavailable")) + '</span>';
    return;
  }
  el.innerHTML = names.map(name => {
    const live = caps[name] === true;
    const missing = !live && expected.has(name);
    const dot = live ? "dot-ok" : (missing ? "dot-warn" : "dot-off");
    const title = escapeHtml(live ? tr("dash.cap_live") : (missing ? tr("dash.cap_missing") : tr("dash.cap_not_configured")));
    return '<span class="cap' + (live ? "" : " off") + '" title="' + title + '"><span class="status-dot ' + dot + '"></span>' +
      escapeHtml(capabilityLabel(name)) + '</span>';
  }).join("");
}

function fmtMb(v) {
  if (v === null || v === undefined) return "?";
  return v >= 1024 ? (v / 1024).toFixed(1) + " GB" : Math.round(v) + " MB";
}

function gpuBar(pct) {
  const v = Math.max(0, Math.min(100, Number(pct) || 0));
  return '<div class="gpu-bar"><span class="' + (v >= 90 ? "hot" : "") + '" style="width:' + v.toFixed(1) + '%"></span></div>';
}

function dashLiveRow(label, pct, valueHtml, title) {
  const bar = pct === null ? '<div class="gpu-bar"></div>' : gpuBar(pct);
  return (
    '<div class="gpu-live-row"' + (title ? ' title="' + escapeHtml(title) + '"' : '') + '>' +
      '<span class="gpu-live-name muted">' + escapeHtml(label) + '</span>' +
      bar +
      '<span class="gpu-live-val">' + valueHtml + '</span>' +
    '</div>'
  );
}

function dashUsedTotal(usedMb, totalMb) {
  return fmtMb(usedMb) + ' <span class="muted">/ ' + fmtMb(totalMb) + '</span>';
}

function renderDashLive(n, telemetry) {
  const hw = n.hardware || {};
  const rows = [];

  const cpu = liveNumber(hw.cpu_util_pct);
  rows.push(dashLiveRow("CPU", cpu === null ? null : Math.min(cpu, 100),
    cpu === null ? '<span class="muted">&mdash;</span>' : Math.round(Math.min(cpu, 100)) + " %"));

  const ramTotal = liveNumber(hw.ram_total_mb || hw.memory_total_mb);
  const ramFree = liveNumber(hw.ram_free_mb);
  if (ramTotal && ramFree !== null) {
    const used = Math.max(0, ramTotal - ramFree);
    rows.push(dashLiveRow("RAM", (used / ramTotal) * 100, dashUsedTotal(used, ramTotal), tr("dash.ram_used_total")));
  } else {
    rows.push(dashLiveRow("RAM", null, '<span class="muted">&mdash;</span>'));
  }

  const diskTotal = liveNumber(hw.disk_total_gb);
  const diskFree = liveNumber(hw.disk_free_gb !== undefined && hw.disk_free_gb !== null ? hw.disk_free_gb
    : (hw.disk_free_mb ? hw.disk_free_mb / 1024 : null));
  if (diskTotal && diskFree !== null) {
    const used = Math.max(0, diskTotal - diskFree);
    rows.push(dashLiveRow("HDD", (used / diskTotal) * 100,
      fmtGb(used) + ' <span class="muted">/ ' + fmtGb(diskTotal) + ' GB</span>', tr("dash.disk_used_total")));
  } else {
    rows.push(dashLiveRow("HDD", null, '<span class="muted">&mdash;</span>'));
  }

  const node = (telemetry || []).find(t => t.node_id === n.node_id);
  const gpus = node && Array.isArray(node.gpus) ? node.gpus : [];
  gpus.forEach((g, i) => {
    const name = g.name || ("GPU " + i);
    const util = liveNumber(g.utilization_pct);
    const label = gpus.length > 1 ? (name + " (" + i + ")") : name;
    rows.push(dashLiveRow(label, util, util === null ? '<span class="muted">&mdash;</span>' : Math.round(util) + " %", name));
    const total = liveNumber(g.vram_total_mb);
    const used = liveNumber(g.vram_used_mb);
    const vramLabel = gpus.length > 1 ? ("VRAM " + i) : "VRAM";
    if (total && used !== null) {
      rows.push(dashLiveRow(vramLabel, (used / total) * 100, dashUsedTotal(used, total), name + ": " + tr("dash.vram_used_total")));
    } else {
      rows.push(dashLiveRow(vramLabel, null, '<span class="muted">&mdash;</span>', name));
    }
  });

  const stale = node && !node.online && gpus.length ? '<div class="gpu-live-note muted">' + escapeHtml(tr("dash.gpu_stale")) + '</div>' : "";
  return '<div class="gpu-live">' + rows.join("") + stale + '</div>';
}

function dashLlmSeen(iso) {
  const d = iso ? new Date(iso) : null;
  if (!d || isNaN(d)) return "-";
  return d.toDateString() === new Date().toDateString()
    ? d.toLocaleTimeString()
    : d.toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
}

function dashLlmCallsTotal(series) {
  return (Array.isArray(series) ? series : []).reduce((a, b) => a + (Number(b.calls) || 0), 0);
}

function renderDashLlmChart(series) {
  const buckets = Array.isArray(series) ? series : [];
  if (!buckets.length) return "";
  const W = 1000, H = 190, left = 40, right = 10, top = 10, bottom = 26;
  const plotW = W - left - right, plotH = H - top - bottom;
  const calls = buckets.map(b => Number(b.calls) || 0);
  const peak = Math.max(1, ...calls);
  // Round the axis top up to an even number so the middle gridline is a whole number.
  const maxCalls = peak <= 4 ? peak : Math.ceil(peak / 2) * 2;
  const slot = plotW / buckets.length;
  const barW = Math.max(2, slot * 0.7);
  const baseY = top + plotH;
  const yOf = v => baseY - (v / maxCalls) * plotH;
  let svg = '';
  [maxCalls, maxCalls / 2, 0].forEach(v => {
    const y = yOf(v).toFixed(1);
    svg += '<line class="' + (v === 0 ? 'axis' : 'grid') + '" x1="' + left + '" y1="' + y + '" x2="' + (W - right) + '" y2="' + y + '"></line>';
    svg += '<text x="' + (left - 6) + '" y="' + (yOf(v) + 4).toFixed(1) + '" text-anchor="end">' + (Number.isInteger(v) ? v : v.toFixed(1)) + '</text>';
  });
  buckets.forEach((b, i) => {
    const h = calls[i] / maxCalls * plotH;
    const x = left + i * slot + (slot - barW) / 2;
    const start = b.start ? new Date(b.start) : null;
    const label = start && !isNaN(start) ? start.toLocaleString(RG_LANG, { weekday: "short", hour: "2-digit", minute: "2-digit" }) : "";
    const tokens = Number(b.completion_tokens) || 0;
    svg += '<rect class="bar" x="' + x.toFixed(1) + '" y="' + (baseY - h).toFixed(1) + '" width="' + barW.toFixed(1) +
      '" height="' + h.toFixed(1) + '"><title>' + escapeHtml(label) + ': ' +
      escapeHtml(tr(calls[i] === 1 ? "dash.llm_calls_one" : "dash.llm_calls_many", { count: calls[i] })) + ', ' +
      escapeHtml(tr("dash.llm_completion_tokens", { count: tokens.toLocaleString(RG_LANG) })) + '</title></rect>';
    if (i % 3 === 0 && start && !isNaN(start)) {
      svg += '<text x="' + (left + i * slot + slot / 2).toFixed(1) + '" y="' + (H - 7) + '" text-anchor="middle">' +
        escapeHtml(start.toLocaleTimeString(RG_LANG, { hour: "2-digit", minute: "2-digit" })) + '</text>';
    }
  });
  return (
    '<div class="llm-live-chart">' +
      '<div class="llm-live-chart-title muted">' + escapeHtml(tr("dash.llm_chart_title")) + '</div>' +
      '<svg viewBox="0 0 ' + W + ' ' + H + '" role="img" aria-label="' + escapeHtml(tr("dash.llm_chart_title")) + '">' + svg + '</svg>' +
    '</div>'
  );
}

function llmStat(label, value, sub) {
  return '<div class="activity-item"><div class="stat-label">' + escapeHtml(label) + '</div>' +
    '<div class="stat-value">' + value + '</div>' +
    (sub ? '<div class="stat-sub">' + escapeHtml(sub) + '</div>' : '') + '</div>';
}

function renderDashLlmTelemetry(t) {
  const el = document.getElementById("dashLlmLive");
  if (!el) return;
  t = t || {};
  const depth = Number(t.queue_depth) || 0;
  const peak = Number(t.peak_queue_depth) || 0;
  const hours = Math.round((Number(t.window_seconds) || 86400) / 3600);
  let html = (
    '<div class="llm-stats">' +
      llmStat(tr("dash.llm_queue_depth"), String(depth), tr("dash.llm_requests_in_flight")) +
      llmStat(tr("dash.llm_peak_queue"), String(peak), tr("dash.llm_last_hours", { hours: hours })) +
      llmStat(tr("dash.llm_calls"), String(dashLlmCallsTotal(t.series)), tr("dash.llm_last_hours", { hours: hours })) +
    '</div>'
  );
  const models = Array.isArray(t.models) ? t.models : [];
  if (!models.length) {
    html += '<p class="muted">' + escapeHtml(tr("dash.llm_no_inferences")) + '</p>';
  } else {
    const avgNote = escapeHtml(tr("dash.llm_average_note", { hours: hours }));
    html += '<table class="svc-table llm-table"><colgroup><col style="width:34%"><col style="width:16%"><col style="width:11%">' +
      '<col style="width:11%"><col style="width:8%"><col style="width:8%"><col style="width:12%"></colgroup>' +
      '<thead><tr><th>' + escapeHtml(tr("dash.llm_col_model")) + '</th><th>' + escapeHtml(tr("dash.llm_col_machine")) + '</th>' +
      '<th class="num">' + escapeHtml(tr("dash.llm_col_tps_last")) + '</th>' +
      '<th class="num" title="' + avgNote + '">' + escapeHtml(tr("dash.llm_col_tps_avg")) + '</th>' +
      '<th class="num">' + escapeHtml(tr("dash.llm_col_calls")) + '</th><th class="num">' + escapeHtml(tr("dash.llm_col_in_flight")) + '</th>' +
      '<th class="num">' + escapeHtml(tr("dash.llm_col_last_seen")) + '</th></tr></thead><tbody>' +
      models.map(m => {
        return (
          '<tr>' +
            '<td class="model">' + escapeHtml(m.model || tr("dash.llm_unknown_model")) + '</td>' +
            '<td>' + (m.host ? escapeHtml(m.host) : '<span class="muted">&mdash;</span>') + '</td>' +
            '<td class="num">' + (Number(m.tokens_per_sec) || 0).toFixed(1) + '</td>' +
            '<td class="num" title="' + avgNote + '">' + (Number(m.avg_tokens_per_sec) || 0).toFixed(1) + '</td>' +
            '<td class="num">' + (Number(m.samples) || 0) + '</td>' +
            '<td class="num">' + (Number(m.in_flight) || 0) + '</td>' +
            '<td class="num muted">' + escapeHtml(dashLlmSeen(m.last_seen)) + '</td>' +
          '</tr>'
        );
      }).join("") +
      '</tbody></table>';
  }
  html += renderDashLlmChart(t.series);
  el.innerHTML = html;
}

function renderDashNodes(nodes, gpuTelemetry) {
  const grid = document.getElementById("dashNodeGrid");
  if (!nodes.length) {
    grid.innerHTML = '<p class="muted">' + escapeHtml(tr("dash.no_paired_nodes")) + ' <a class="manage-link" href="/cluster">' + escapeHtml(tr("dash.pair_node_in_cluster")) + '</a>.</p>';
    return;
  }
  if (hasSelectionInside(grid)) return;
  grid.innerHTML = nodes.map(n => {
    const roles = dashNodeRoles(n);
    return (
      '<div class="node-card dash-node" data-node="' + escapeHtml(n.node_id) + '">' +
        '<div class="node-head">' +
          '<div>' +
            '<span class="status-dot ' + (n.online ? "dot-ok" : "dot-offline") + '"></span>' +
            '<strong>' + escapeHtml(n.hostname || n.node_id) + '</strong>' +
            (n.ip ? ' <span class="muted">&middot; ' + escapeHtml(n.ip) + '</span>' : '') +
          '</div>' +
        '</div>' +
        '<div class="meta-line">' +
          '<span class="' + (n.online ? 'txt-ok' : 'txt-err') + '">' + escapeHtml(n.online ? tr("nodes.online") : tr("nodes.offline")) + '</span> &middot; ' + escapeHtml(nodeModeLabel(n.mode)) +
        '</div>' +
        renderNodeAgentLine(n) +
        renderNodeStackLine(n, false) +
        '<div class="role-pills">' + renderDashRolePills(roles) + '</div>' +
        '<div class="meta-line">' + fmtNodeContainers(n.containers) + '</div>' +
        renderDashLive(n, gpuTelemetry) +
        renderNodeOtherError(n) +
        '<div style="margin-top:.4rem"><a class="manage-link" href="/cluster">' + escapeHtml(tr("dash.manage_in_cluster")) + '</a></div>' +
      '</div>'
    );
  }).join("");
  updateDeployElapsed();
}

function renderDashClients(clients) {
  const grid = document.getElementById("dashClientGrid");
  if (!grid) return;
  if (!clients.length) {
    grid.innerHTML = '<p class="muted">' + escapeHtml(tr("dash.no_clients_online")) + '</p>';
    return;
  }
  if (hasSelectionInside(grid)) return;
  const rows = clients.map(c => (
    '<tr>' +
      '<td class="client-dot"><span class="status-dot dot-ok"></span></td>' +
      '<td class="client-ident">' + escapeHtml(c.client && c.client !== "unknown" ? c.client : tr("dash.unknown_client")) + '</td>' +
      '<td>' + escapeHtml(c.username || "-") + '</td>' +
      '<td class="nowrap">' + escapeHtml(c.ip || "-") + '</td>' +
      '<td class="nowrap client-extra">' + escapeHtml(dashLlmSeen(c.connected_since)) + '</td>' +
      '<td class="nowrap client-extra">' + escapeHtml(dashLlmSeen(c.last_seen)) + '</td>' +
    '</tr>'
  )).join('');
  grid.innerHTML =
    '<table class="svc-table storage-table clients-table">' +
      '<thead><tr>' +
        '<th></th>' +
        '<th>' + escapeHtml(tr("dash.client")) + '</th>' +
        '<th>' + escapeHtml(tr("dash.client_user")) + '</th>' +
        '<th>' + escapeHtml(tr("dash.client_ip")) + '</th>' +
        '<th class="client-extra">' + escapeHtml(tr("dash.connected_since")) + '</th>' +
        '<th class="client-extra">' + escapeHtml(tr("dash.last_seen")) + '</th>' +
      '</tr></thead>' +
      '<tbody>' + rows + '</tbody>' +
    '</table>';
}

function activityItem(label, value, sub) {
  return (
    '<div class="activity-item">' +
      '<div class="stat-label">' + label + '</div>' +
      '<div class="stat-value">' + value + '</div>' +
      (sub ? '<div class="stat-sub">' + sub + '</div>' : '') +
    '</div>'
  );
}

function renderDashActivity(stats) {
  const el = document.getElementById("dashActivityGrid");
  if (!stats || stats.available === false) {
    el.innerHTML = '<p class="muted">' + escapeHtml(tr("dash.activity_unavailable")) + '</p>';
    return;
  }
  const mem = stats.memory || {};
  const memValue = (mem.summarized || 0) + ' <span class="muted" style="font-size:.9rem">/ ' + (mem.conversations || 0) + '</span>';
  const memSub = escapeHtml(tr("dash.mem_summary", { missing: mem.missing || 0, stale: mem.stale || 0 }) +
    (mem.without_vector ? " · " + tr("dash.mem_without_vector", { count: mem.without_vector }) : ""));
  el.innerHTML =
    activityItem(escapeHtml(tr("dash.users")), stats.users || 0) +
    activityItem(escapeHtml(tr("dash.active_users")), stats.active_users || 0, escapeHtml(tr("dash.last_24h"))) +
    activityItem(escapeHtml(tr("dash.running_agent_jobs")), stats.running_agent_jobs || 0) +
    activityItem(escapeHtml(tr("dash.cameras")), (stats.cameras_online || 0) + ' <span class="muted" style="font-size:.9rem">/ ' + (stats.cameras || 0) + '</span>', escapeHtml(tr("dash.online_lower"))) +
    activityItem(escapeHtml(tr("dash.memory_summaries")), memValue, memSub);
}


function fmtStorageBytes(bytes) {
  const n = Number(bytes || 0);
  if (!Number.isFinite(n) || n <= 0) return "0 B";
  if (n < 1024) return Math.round(n) + " B";
  if (n < 1024 * 1024) return (n / 1024).toFixed(1) + " KB";
  if (n < 1024 * 1024 * 1024) return (n / (1024 * 1024)).toFixed(1) + " MB";
  return (n / (1024 * 1024 * 1024)).toFixed(2) + " GB";
}

function fmtStorageLimitMb(mb) {
  const n = Number(mb || 0);
  if (n <= 0) return "";
  if (n >= 1024 && n % 1024 === 0) return (n / 1024) + " GB";
  if (n >= 1024) return (n / 1024).toFixed(1) + " GB";
  return n + " MB";
}

function fmtStorageDate(epoch) {
  if (epoch === null || epoch === undefined || !Number.isFinite(Number(epoch))) return "—";
  try {
    return new Date(Number(epoch) * 1000).toISOString().slice(0, 10);
  } catch (_) {
    return "—";
  }
}

function fmtStorageLimits(k) {
  const parts = [];
  if (k.limit_days > 0) parts.push(tr("dash.storage_days_short", { days: k.limit_days }));
  if (k.limit_max_mb > 0) {
    let sz = fmtStorageLimitMb(k.limit_max_mb);
    if (k.scope === "per_user") sz = tr("dash.storage_per_user", { size: sz });
    else if (k.scope === "per_contact") sz = tr("dash.storage_per_contact", { size: sz });
    parts.push(sz);
  }
  return parts.length ? parts.join(" · ") : tr("dash.storage_no_limit");
}

function renderDashStorage(storage) {
  const card = document.getElementById("dashStorage");
  const body = document.getElementById("dashStorageBody");
  if (!card || !body) return;
  if (!storage || !Array.isArray(storage.kinds)) {
    card.classList.remove("has-warning");
    body.innerHTML = '<p class="muted">' + escapeHtml(tr("dash.storage_unavailable")) + "</p>";
    return;
  }
  const hasWarn = Boolean(storage.has_low_disk);
  card.classList.toggle("has-warning", hasWarn);

  const parts = [];
  const lowNodes = (storage.nodes || []).filter(n => n.low_disk);
  if (lowNodes.length) {
    const names = lowNodes.map(n => {
      const free = n.disk_free_gb !== null && n.disk_free_gb !== undefined ? fmtGb(n.disk_free_gb) + " GB" : "—";
      const pct = n.disk_free_pct !== null && n.disk_free_pct !== undefined ? (n.disk_free_pct + "%") : "";
      return n.hostname + " (" + free + (pct ? ", " + pct : "") + ")";
    }).join(", ");
    parts.push('<div class="storage-warn-banner">' + escapeHtml(tr("dash.storage_low_disk_warn", { nodes: names })) + "</div>");
  }

  const rows = storage.kinds.map(k => (
    "<tr>" +
      "<td>" + escapeHtml(tr("dash.storage_kind_" + k.kind)) + "</td>" +
      '<td class="num">' + escapeHtml(fmtStorageBytes(k.bytes)) + "</td>" +
      '<td class="num">' + escapeHtml(String(k.items ?? 0)) + "</td>" +
      '<td class="num muted">' + escapeHtml(fmtStorageDate(k.oldest_at)) + "</td>" +
      '<td class="muted">' + escapeHtml(fmtStorageLimits(k)) + "</td>" +
    "</tr>"
  )).join("");

  parts.push(
    '<table class="svc-table storage-table">' +
      "<thead><tr>" +
        "<th>" + escapeHtml(tr("dash.storage_col_kind")) + "</th>" +
        '<th class="num">' + escapeHtml(tr("dash.storage_col_size")) + "</th>" +
        '<th class="num">' + escapeHtml(tr("dash.storage_col_items")) + "</th>" +
        '<th class="num">' + escapeHtml(tr("dash.storage_col_oldest")) + "</th>" +
        "<th>" + escapeHtml(tr("dash.storage_col_limits")) + "</th>" +
      "</tr></thead>" +
      "<tbody>" + rows + "</tbody>" +
    "</table>"
  );

  const nodes = Array.isArray(storage.nodes) ? storage.nodes : [];
  if (nodes.length) {
    const nodeRows = nodes.map(n => {
      const hasDisk = n.disk_total_gb !== null && n.disk_total_gb !== undefined && n.disk_free_gb !== null && n.disk_free_gb !== undefined && n.disk_total_gb > 0;
      const usedPct = hasDisk ? Math.max(0, Math.min(100, ((n.disk_total_gb - n.disk_free_gb) / n.disk_total_gb) * 100)) : null;
      const bar = usedPct === null
        ? '<div class="gpu-bar"></div>'
        : '<div class="gpu-bar"><span class="' + (n.low_disk || usedPct >= 90 ? "hot" : "") + '" style="width:' + usedPct.toFixed(1) + '%"></span></div>';
      const val = hasDisk
        ? escapeHtml(tr("dash.storage_node_free", { free: fmtGb(n.disk_free_gb), total: fmtGb(n.disk_total_gb), pct: n.disk_free_pct }))
        : '<span class="muted">&mdash;</span>';
      const status = n.low_disk ? '<span class="storage-low-pill">' + escapeHtml(tr("dash.storage_low_badge")) + "</span>" : "";
      return (
        '<div class="storage-node-row">' +
          '<div class="storage-node-name" title="' + escapeHtml(n.hostname) + '">' + escapeHtml(n.hostname) + "</div>" +
          bar +
          '<div class="storage-node-val">' + val + "</div>" +
          '<div class="storage-node-status">' + status + "</div>" +
        "</div>"
      );
    }).join("");
    parts.push('<div class="storage-nodes">' + nodeRows + "</div>");
  }

  body.innerHTML = parts.join("");
}

let blockedSendersCache = [];

function setBlockedSendersMsg(text, kind) {
  const el = document.getElementById("dashBlockedSendersMsg");
  if (!el) return;
  if (!text) {
    el.textContent = "";
    el.className = "msg hidden";
    return;
  }
  el.textContent = text;
  el.className = "msg" + (kind ? (" " + kind) : "");
}

function fmtBlockedTime(ts) {
  if (typeof ts !== "number" || !isFinite(ts) || ts <= 0) return "—";
  const d = new Date(ts * 1000);
  return isNaN(d) ? "—" : d.toLocaleString(RG_LANG);
}

function renderDashBlockedSenders(items) {
  blockedSendersCache = Array.isArray(items) ? items : [];
  const card = document.getElementById("dashBlockedSenders");
  const body = document.getElementById("dashBlockedSendersBody");
  if (!card || !body) return;
  if (!blockedSendersCache.length) {
    card.classList.add("hidden");
    body.innerHTML = "";
    return;
  }
  card.classList.remove("hidden");
  const rows = blockedSendersCache.map(item => {
    const ch = String(item.channel || "").toLowerCase();
    const badgeLabel = ch === "matrix" ? tr("dash.blocked_channel_matrix") : tr("dash.blocked_channel_email");
    const targetParts = [];
    if (item.contact_name) targetParts.push("<strong>" + escapeHtml(item.contact_name) + "</strong>");
    if (item.context) targetParts.push(escapeHtml(item.context));
    const targetHtml = targetParts.length ? targetParts.join(' <span class="muted">&middot;</span> ') : '<span class="muted">&mdash;</span>';
    const idNum = Number(item.id);
    return (
      '<tr data-blocked-id="' + idNum + '">' +
        '<td><span class="blocked-badge ' + escapeHtml(ch) + '">' + escapeHtml(badgeLabel) + "</span></td>" +
        '<td class="client-ident"><code>' + escapeHtml(item.sender || "") + "</code></td>" +
        "<td>" + targetHtml + "</td>" +
        '<td class="num">' + escapeHtml(String(item.count || 1)) + "</td>" +
        '<td class="nowrap muted">' + escapeHtml(fmtBlockedTime(item.last_seen)) + "</td>" +
        '<td class="blocked-actions">' +
          '<button type="button" onclick="whitelistBlockedSender(' + idNum + ')">' + escapeHtml(tr("dash.blocked_whitelist")) + "</button>" +
          '<button type="button" class="secondary" onclick="dismissBlockedSender(' + idNum + ')">' + escapeHtml(tr("dash.blocked_dismiss")) + "</button>" +
        "</td>" +
      "</tr>"
    );
  }).join("");
  body.innerHTML =
    '<table class="svc-table">' +
      "<thead><tr>" +
        "<th>" + escapeHtml(tr("dash.blocked_col_channel")) + "</th>" +
        "<th>" + escapeHtml(tr("dash.blocked_col_sender")) + "</th>" +
        "<th>" + escapeHtml(tr("dash.blocked_col_context")) + "</th>" +
        '<th class="num">' + escapeHtml(tr("dash.blocked_col_count")) + "</th>" +
        "<th>" + escapeHtml(tr("dash.blocked_col_last_seen")) + "</th>" +
        "<th></th>" +
      "</tr></thead>" +
      "<tbody>" + rows + "</tbody>" +
    "</table>";
}

async function whitelistBlockedSender(id) {
  setBlockedSendersMsg("", "");
  try {
    const res = await apiFetch("/api/cluster/blocked-senders/" + encodeURIComponent(id) + "/whitelist", { method: "POST" });
    renderDashBlockedSenders(blockedSendersCache.filter(item => Number(item.id) !== Number(id)));
    setBlockedSendersMsg(tr("dash.blocked_whitelisted", { sender: (res && res.sender) || "" }), "ok");
  } catch (err) {
    setBlockedSendersMsg(err.message, "err");
  }
}

async function dismissBlockedSender(id) {
  setBlockedSendersMsg("", "");
  try {
    await apiFetch("/api/cluster/blocked-senders/" + encodeURIComponent(id), { method: "DELETE" });
    renderDashBlockedSenders(blockedSendersCache.filter(item => Number(item.id) !== Number(id)));
  } catch (err) {
    setBlockedSendersMsg(err.message, "err");
  }
}

function renderDashboard(data) {
  dashData = data;
  const cname = (data.cluster && data.cluster.name) || "";
  document.getElementById("headerCluster").textContent = cname ? ("· " + cname) : "";
  document.title = cname ? ("Rückgrat · Dashboard (" + cname + ")") : "Rückgrat · Dashboard";
  renderDashUpdates(data);
  renderDashSummary(data);
  renderDashCapabilities(data.hub || {});
  const simulated = document.getElementById("dashSimulatedOffline");
  if (simulated) simulated.classList.toggle("hidden", !data.simulate_offline);
  renderDashNodes(data.nodes || [], data.gpu_telemetry || []);
  renderDashStorage(data.storage || null);
  renderDashClients(Array.isArray(data.clients) ? data.clients : []);
  renderDashLlmTelemetry(data.llm_telemetry);
  renderDashActivity(data.stats || {});
}

async function loadDashboard() {
  if (dashLoading) return;
  dashLoading = true;
  const errBox = document.getElementById("dashError");
  try {
    const [data, blocked] = await Promise.all([
      apiFetch("/api/dashboard"),
      apiFetch("/api/cluster/blocked-senders").catch(() => null),
    ]);
    showApp();
    errBox.classList.add("hidden");
    renderDashboard(data);
    if (blocked && Array.isArray(blocked.blocked_senders)) {
      renderDashBlockedSenders(blocked.blocked_senders);
    }
  } catch (err) {
    if (err.message !== "Unauthorized") {
      errBox.classList.remove("hidden");
      errBox.textContent = tr("dash.load_failed", { err: err.message });
    }
  } finally {
    dashLoading = false;
  }
}

window.onHubLogin = loadDashboard;
setInterval(() => { if (getToken() && !document.hidden) loadDashboard(); }, 3000);
document.addEventListener("visibilitychange", () => { if (!document.hidden && getToken()) loadDashboard(); });
setInterval(updateDeployElapsed, 1000);
"""

    def __init__(self, shell: HubShell | None = None) -> None:
        self._shell = shell or HubShell()

    def render(self, cluster_name: str = "", lang: str = "en") -> str:
        return self._shell.render(
            active="dashboard",
            title="Dashboard",
            title_key="nav.dashboard",
            cluster_name=cluster_name,
            lang=lang,
            content=self._CONTENT,
            styles=self._STYLES,
            script=self._SCRIPT,
        )
