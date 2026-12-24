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
  .llm-live-head { display: flex; gap: 1.5rem; flex-wrap: wrap; margin-bottom: .8rem; }
  .llm-live-chart { margin-top: 1rem; }
  .llm-live-chart-title { font-size: .78rem; margin-bottom: .3rem; }
  .llm-live-chart svg { display: block; width: 100%; height: 130px; }
  .llm-live-chart .bar { fill: var(--accent); }
  .llm-live-chart .bar:hover { fill: var(--accent-hover); }
  .llm-live-chart .axis { stroke: var(--border); stroke-width: 1; }
  .llm-live-chart text { fill: var(--muted); font-size: 10px; }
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
  @media (max-width: 900px) {
    .dash-node-grid { grid-template-columns: 1fr; }
  }
"""

    _CONTENT = r"""    <div id="dashError" class="msg err hidden"></div>

    <section id="dashUpdates" class="updates-card">
      <div class="updates-head">
        <h2 id="dashUpdatesTitle"><span id="dashUpdatesDot" class="status-dot dot-off"></span><span id="dashUpdatesTitleText">Updates</span></h2>
        <div class="updates-meta">
          <span id="dashUpdatesChecked" class="muted"></span>
          <button type="button" id="dashCheckUpdates" class="secondary" onclick="checkDashUpdates()">Check for updates</button>
        </div>
      </div>
      <div class="updates-rows">
        <div class="update-row">
          <div class="update-row-info">
            <div class="update-row-label">Stack (Hub &amp; Nodes)</div>
            <div id="dashSourceStatus" class="update-row-status"><span class="muted">Loading update status...</span></div>
          </div>
          <div class="update-row-actions">
            <button type="button" id="dashDeployBtn" class="hidden" onclick="deployDashUpdates()">Apply &amp; Deploy</button>
          </div>
        </div>
        <div class="update-row">
          <div class="update-row-info">
            <div class="update-row-label">Node Agents (<code>rueckgrat-agent</code>)</div>
            <div id="dashAgentStatus" class="update-row-status"><span class="muted">Loading agent status...</span></div>
          </div>
          <div class="update-row-actions">
            <button type="button" id="dashUpdateAgentsBtn" class="hidden" onclick="updateDashAgents()">Update all agents</button>
          </div>
        </div>
      </div>
      <div id="dashUpdateActionMsg" class="msg hidden"></div>
    </section>

    <div id="dashSummary" class="stat-grid">
      <div class="stat-card"><div class="stat-label">Hub Status</div><div class="stat-value muted">Loading...</div></div>
    </div>

    <section id="dashCapabilities">
      <h2>Capabilities</h2>
      <div id="capStrip" class="cap-strip"><span class="muted">Loading...</span></div>
      <div id="dashSimulatedOffline" class="hidden" style="margin-top:.6rem"><span class="cap" style="color:#fbbf24;border-color:#6b4f12" title="Debug Tools: Offline Simulation"><span class="status-dot dot-warn"></span>Simulated offline is on: the hub acts as if there were no internet</span></div>
    </section>

    <section id="dashNodes">
      <div class="section-head">
        <h2>Paired Nodes</h2>
        <a class="manage-link" href="/cluster">Manage in Cluster</a>
      </div>
      <div id="dashNodeGrid" class="dash-node-grid"><p class="muted">Loading nodes...</p></div>
    </section>

    <section id="dashLlmTelemetry">
      <h2>Live LLM Telemetry</h2>
      <div id="dashLlmLive"><p class="muted">Loading LLM telemetry...</p></div>
    </section>

    <section id="dashServices">
      <h2>Active Services &amp; Models</h2>
      <div id="dashServiceTable"><p class="muted">Loading services...</p></div>
    </section>

    <section id="dashActivity">
      <h2>Activity</h2>
      <div id="dashActivityGrid" class="activity-grid"><p class="muted">Loading activity...</p></div>
    </section>
"""

    _SCRIPT = r"""
const CAPABILITY_LABELS = {
  llm: "LLM",
  instruct_llm: "Instruct LLM",
  tts: "TTS",
  stt: "STT",
  image: "Image",
  decision: "Decision",
  embedding: "Embedding",
  internet: "Internet",
  library: "NOMAD Library",
  offline_map: "NOMAD Map",
};

const MODEL_SLOT_LABELS = {
  llama: "Primary LLM",
  instruct_llama: "Instruct",
  tts: "TTS",
  image_sfw: "Image SFW",
  image_nsfw: "Image NSFW",
};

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
  if (!roles.length) return '<span class="muted" style="font-size:.85rem">No services assigned</span>';
  return roles.map(r => '<span class="pill"><span class="role-dot" style="background:' + roleColor(r) + '"></span>' + escapeHtml(r) + '</span>').join("");
}

function containerRunning(c) {
  const state = String((c && (c.state || c.status)) || "").toLowerCase();
  return state === "running" || state.startsWith("running") || state === "up" || state.startsWith("up ");
}

function fmtDashContainers(list) {
  if (!Array.isArray(list) || !list.length) return "No containers reported";
  const running = list.filter(containerRunning).length;
  return running + " / " + list.length + " containers running · " +
    list.map(c => escapeHtml(c.name || c.service || "?") + ": " + escapeHtml(c.state || c.status || "unknown")).join(" · ");
}

function deployBadge(n) {
  const status = n.deploy_status || (n.synced ? "Synced" : "Pending");
  let cls = "pill";
  if (status === "Synced") cls = "pill ok";
  else if (status === "Failed") cls = "pill err";
  else if (status === "Canceled") cls = "pill";
  else cls = "pill pending";
  return '<span class="' + cls + '">' + escapeHtml(status) + '</span>';
}

function runtimeBadge(n) {
  const state = n.runtime_state || "";
  if (!state) return "";
  const labels = { stopped: "Stopped", initialising: "Initialising", ready: "Ready" };
  const classes = { stopped: "pill err", initialising: "pill warn", ready: "pill ok" };
  const titles = {
    stopped: "The node's services are not running",
    initialising: "The node is starting and loading its services",
    ready: "The node has finished starting"
  };
  return ' <span class="' + (classes[state] || "pill") + '" title="' + escapeHtml(titles[state] || "") + '">' +
    escapeHtml(labels[state] || state) + '</span>';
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

function renderDashDeployStrip(n) {
  const status = n.deploy_status || (n.synced ? "Synced" : "Pending");
  const synced = status === "Synced";
  const d = n.deploy || {};
  const nid = escapeHtml(n.node_id);
  const failed = status === "Failed";
  const canceled = status === "Canceled";
  const canceling = status === "Canceling\u2026";
  let message = d.message || "";
  if (status === "Pending") message = "Waiting for the node to pick up the update";
  if (status === "Queued" && !message) message = "Queued for deployment";
  if (canceled && !message) message = "Canceled by user";
  if (canceling && !message) message = "Cancel requested\u2026";
  const lines = Array.isArray(d.log_tail) ? d.log_tail.slice() : [];
  if (failed && d.error) {
    String(d.error).split("\n").forEach(l => { if (l && !lines.includes(l)) lines.push(l); });
  }
  const showLog = lines.length > 0 && status !== "Pending";
  const started = (status !== "Pending" && !canceled && Number(d.started_at) > 0) ? String(Number(d.started_at)) : "";
  const cls = "deploy-strip" + (failed ? " failed" : "") + (canceled ? " canceled" : "") + (canceling ? " canceling" : "");
  const logHtml = showLog
        ? '<details data-deploy-log="' + nid + '" data-deploy-synced="' + (synced ? "1" : "0") + '"' + (deployLogIsOpen(n.node_id, synced) ? " open" : "") + '>' +
            '<summary>Deploy log <button type="button" class="secondary copy-log-btn" data-copy-log>Copy</button></summary>' +
            '<pre class="deploy-log" data-deploy-log-pre="' + nid + '">' + escapeHtml(lines.join("\n")) + '</pre>' +
          '</details>'
        : '';
  // once Synced only the (collapsed) deploy log of the last deploy stays, without the progress strip
  if (synced) return showLog ? '<div class="deploy-strip synced">' + logHtml + '</div>' : "";
  return (
    '<div class="' + cls + '">' +
      '<div class="deploy-head">' +
        (started ? '<span class="muted deploy-elapsed" data-started="' + escapeHtml(started) + '"></span>' : '') +
        (message ? '<span class="muted">' + (started ? '&middot; ' : '') + escapeHtml(message) + '</span>' : '') +
      '</div>' +
      deployBarHtml(d, failed || canceled) +
      logHtml +
    '</div>'
  );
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

function dashAgentVersion(v) {
  v = String(v || "").trim();
  return v ? ("v" + v.replace(/^v/, "")) : "an unknown version";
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

function renderDashAgentStatus(data, ag) {
  const el = document.getElementById("dashAgentStatus");
  const btn = document.getElementById("dashUpdateAgentsBtn");
  const nodes = Array.isArray(data.nodes) ? data.nodes : [];
  const u = (data && data.updates) || {};
  const offline = !!(u.offline || (ag && ag.status === "offline"));
  if (!nodes.length) {
    if (el) el.innerHTML = '<span class="status-dot dot-off"></span><span class="muted">No paired agents yet</span>';
    if (btn) btn.classList.add("hidden");
    return { hasUpdate: false, hasError: false };
  }
  const name = n => escapeHtml(n.hostname || n.node_id);
  const outdatedIds = new Set((Array.isArray(ag.outdated_nodes) ? ag.outdated_nodes : []).map(n => n.node_id));
  const outdated = nodes.filter(n => outdatedIds.has(n.node_id));
  const unqueuedOutdated = outdated.filter(n => !n.agent_update_pending);
  const latest = ag.latest_agent_version ? " (latest release " + escapeHtml(dashAgentVersion(ag.latest_agent_version)) + ")" : "";
  const versions = nodes.map(n => dashAgentVersion(n.agent_version));
  const same = versions.every(v => v === versions[0]);
  const count = nodes.length + " agent" + (nodes.length === 1 ? "" : "s");
  const listed = same
    ? (count + " running " + escapeHtml(versions[0]))
    : nodes.map(n => name(n) + " " + escapeHtml(dashAgentVersion(n.agent_version))).join(", ");
  let dot = "dot-off";
  let text = "";
  const hasUpdate = ag.status === "update_available" && outdated.length > 0;
  const hasError = ag.status === "error";
  if (hasUpdate) {
    dot = "dot-warn";
    text = outdated.length + " node" + (outdated.length === 1 ? "" : "s") +
      " run" + (outdated.length === 1 ? "s" : "") + " a rueckgrat-agent older than the latest GitHub release " +
      escapeHtml(dashAgentVersion(ag.latest_agent_version)) + ": " +
      outdated.map(n => name(n) + " (" + escapeHtml(n.agent_version || "?") + ")").join(", ");
  } else if (ag.status === "up_to_date") {
    dot = "dot-ok";
    const unknown = nodes.filter(n => !String(n.agent_version || "").trim()).length;
    text = "All " + count + " " + (nodes.length === 1 ? "is" : "are") + " up to date" + latest;
    if (!same && versions.every(v => v !== "an unknown version")) text = count + " up to date" + latest + ": " +
      nodes.map(n => name(n) + " " + escapeHtml(dashAgentVersion(n.agent_version))).join(", ");
    if (unknown) text += " &middot; " + unknown + " with an unknown version";
  } else {
    let why = "latest release not checked yet";
    if (ag.status === "error") {
      dot = "dot-err";
      why = "latest release check failed";
    } else if (ag.status === "offline") why = "update checks paused while offline";
    else if (ag.status === "unknown") why = "latest release unknown";
    text = listed + ' <span class="muted">(' + why + ')</span>';
  }
  const queued = nodes.filter(n => n.agent_update_pending);
  if (queued.length) {
    text += " &middot; update queued for " +
      queued.map(n => name(n) + " (to " + escapeHtml(dashAgentVersion(n.agent_update_pending)) + ")").join(", ");
  }
  const failed = nodes.filter(n => String(n.last_error || "").startsWith("Self-update failed:"));
  let agHasError = hasError;
  if (failed.length) {
    dot = "dot-err";
    agHasError = true;
    text += ' <span style="color:var(--err)">&middot; ' +
      failed.map(n => name(n) + ": " + escapeHtml(n.last_error)).join("; ") + "</span>";
  }
  if (el) el.innerHTML = '<span class="status-dot ' + dot + '"></span>' + text;
  if (btn) {
    if (dashAgentUpdating) {
      btn.classList.remove("hidden");
      btn.classList.remove("secondary");
      btn.disabled = true;
      btn.textContent = "Queuing\u2026";
    } else if (hasUpdate && unqueuedOutdated.length && !offline) {
      btn.classList.remove("hidden");
      btn.classList.remove("secondary");
      btn.disabled = false;
      btn.textContent = "Update all agents";
    } else if (hasUpdate && !unqueuedOutdated.length) {
      btn.classList.remove("hidden");
      btn.classList.add("secondary");
      btn.disabled = true;
      btn.textContent = "Update queued";
    } else {
      btn.classList.add("hidden");
    }
  }
  return { hasUpdate: hasUpdate, hasError: agHasError };
}

function renderDashSourceStatus(data, src) {
  const el = document.getElementById("dashSourceStatus");
  const btn = document.getElementById("dashDeployBtn");
  const nodes = Array.isArray(data.nodes) ? data.nodes : [];
  const deploy = (data.cluster && data.cluster.deploy) || {};
  const deploying = (Number(deploy.deploying) || 0) > 0;
  const pending = (Number(deploy.pending) || 0) > 0;
  const status = (src && src.status) || "unknown";
  let html = "";
  if (status === "update_available") {
    html = '<span class="status-dot dot-warn"></span>The source archive on GitHub changed since the last deploy. ' +
      'Apply &amp; Deploy to rebuild hub and nodes from it.';
  } else if (status === "error") {
    const detail = src.error ? (" (" + escapeHtml(src.error) + ")") : "";
    const urlPart = src.source_url ? (' <code>' + escapeHtml(src.source_url) + '</code>') : "";
    html = '<span class="status-dot dot-err"></span>Could not check source archive' + urlPart + detail +
      '. <a href="/cluster">Check the Source URL in Cluster</a>.';
  } else if (status === "up_to_date") {
    let sub = "";
    if (src.deployed_at) {
      const d = new Date(src.deployed_at);
      if (!isNaN(d)) sub = ' <span class="muted">&middot; last deployed ' + escapeHtml(d.toLocaleString()) + '</span>';
    }
    html = '<span class="status-dot dot-ok"></span>Up to date with the configured source archive.' + sub;
  } else if (status === "local_source") {
    html = '<span class="status-dot dot-off"></span>Local directory source active <span class="muted">(GitHub archive check skipped)</span>';
  } else if (status === "offline") {
    html = '<span class="status-dot dot-off"></span><span class="muted">Update checks paused while offline</span>';
  } else if (status === "checking") {
    html = '<span class="status-dot dot-off"></span><span class="muted">Checking source archive\u2026</span>';
  } else {
    html = '<span class="status-dot dot-off"></span><span class="muted">Source archive not compared yet (deploy once to record a baseline)</span>';
  }
  if (el) el.innerHTML = html;
  if (btn) {
    if (!nodes.length || status === "error") {
      btn.classList.add("hidden");
    } else if (dashDeployRunning || deploying) {
      btn.classList.remove("hidden");
      btn.classList.add("secondary");
      btn.disabled = true;
      btn.textContent = "Deploying\u2026";
    } else if (pending) {
      btn.classList.remove("hidden");
      btn.classList.add("secondary");
      btn.disabled = true;
      btn.textContent = "Deploy queued";
    } else if (status === "update_available") {
      btn.classList.remove("hidden");
      btn.classList.remove("secondary");
      btn.disabled = false;
      btn.textContent = "Apply & Deploy";
    } else {
      btn.classList.remove("hidden");
      btn.classList.add("secondary");
      btn.disabled = false;
      btn.textContent = "Redeploy";
    }
  }
  return { hasUpdate: status === "update_available", hasError: status === "error" };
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
  const nodes = Array.isArray(data.nodes) ? data.nodes : [];
  const allGood = !hasUpdate && !hasError && !u.offline && !dashUpdatesChecking && !u.checking &&
    (src.status === "up_to_date" || src.status === "local_source") &&
    (ag.status === "up_to_date" || !nodes.length);
  box.classList.toggle("has-updates", hasUpdate && !hasError);
  box.classList.toggle("has-error", hasError);
  if (dot) {
    dot.className = "status-dot " + (hasError ? "dot-err" : (hasUpdate ? "dot-warn" : (allGood ? "dot-ok" : "dot-off")));
  }
  if (titleText) {
    titleText.textContent = hasUpdate ? "Updates available" : "Updates";
  }
  let info = "";
  if (u.offline) info = "Paused (offline)";
  else if (dashUpdatesChecking || u.checking) info = "Checking for updates\u2026";
  else if (u.checked_at) {
    const d = new Date(u.checked_at);
    if (!isNaN(d)) info = "Checked " + d.toLocaleString();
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
  } catch (err) {
    if (err.message !== "Unauthorized") {
      setDashUpdateMsg("Could not check for updates: " + err.message, "err");
    }
  } finally {
    dashUpdatesChecking = false;
    if (dashData) renderDashUpdates(dashData);
  }
}

async function deployDashUpdates() {
  if (dashDeployRunning) return;
  dashDeployRunning = true;
  setDashUpdateMsg("Queuing deploy across paired nodes\u2026", "");
  if (dashData) renderDashUpdates(dashData);
  try {
    const res = await apiFetch("/api/cluster/updates/deploy", { method: "POST" });
    const count = (res.updated_nodes || []).length;
    setDashUpdateMsg(
      count ? ("Queued deploy for " + count + " node(s) — applies on next heartbeat.") : "No paired nodes to deploy.",
      count ? "ok" : ""
    );
    dashUpdatesOverride = null;
    await loadDashboard();
  } catch (err) {
    if (err.message !== "Unauthorized") {
      setDashUpdateMsg("Deploy failed: " + err.message, "err");
    }
  } finally {
    dashDeployRunning = false;
    if (dashData) renderDashUpdates(dashData);
  }
}

async function updateDashAgents() {
  if (dashAgentUpdating) return;
  if (typeof confirm === "function" && !confirm("Update rueckgrat-agent on every paired node to the latest GitHub release?")) return;
  dashAgentUpdating = true;
  setDashUpdateMsg("Queuing agent update\u2026", "");
  if (dashData) renderDashUpdates(dashData);
  try {
    const res = await apiFetch("/api/cluster/agents/update", {
      method: "POST",
      body: JSON.stringify({}),
    });
    const nodes = res.nodes || [];
    const text = nodes.length
      ? ("Agent update to v" + nodes[0].version + " queued for " + nodes.map(n => n.hostname || n.node_id).join(", ") + " — applies on next heartbeat.")
      : "No paired nodes to update.";
    setDashUpdateMsg(text, nodes.length ? "ok" : "");
    await loadDashboard();
  } catch (err) {
    if (err.message !== "Unauthorized") {
      setDashUpdateMsg("Agent update failed: " + err.message, "err");
    }
  } finally {
    dashAgentUpdating = false;
    if (dashData) renderDashUpdates(dashData);
  }
}

function renderDashSummary(data) {
  const hub = data.hub || {};
  const cluster = data.cluster || {};
  const status = hub.status || "unknown";
  const dot = status === "ok" ? "dot-ok" : (status === "degraded" ? "dot-warn" : "dot-off");
  const hubSub = hub.version ? ("Hub v" + escapeHtml(hub.version)) : "Hub version unknown";
  const deploy = cluster.deploy || {};
  const active = [];
  if (deploy.failed) active.push('<span class="pill err">' + deploy.failed + ' Failed</span>');
  if (deploy.deploying) active.push('<span class="pill pending">' + deploy.deploying + ' Deploying</span>');
  if (deploy.pending) active.push('<span class="pill pending">' + deploy.pending + ' Pending</span>');
  if (deploy.canceled) active.push('<span class="pill">' + deploy.canceled + ' Canceled</span>');
  const deployValue = active.length ? active.join(" ") : '<span class="pill ok">Synced</span>';
  const access = data.access || {};
  const primaryUrl = access.cloudflare_url || access.lan_url || access.chat_url || "";
  const accessVal = access.caddy_enabled
    ? ('<span style="font-size:1rem;word-break:break-all">' + escapeHtml(primaryUrl || "HTTPS enabled") + '</span>')
    : '<span class="muted" style="font-size:1rem">Caddy disabled</span>';
  const accessSubs = [];
  if (access.caddy_enabled && access.chat_url && access.chat_url !== primaryUrl) {
    accessSubs.push("Host: " + escapeHtml(access.chat_url));
  }
  if (access.caddy_enabled && access.lan_url && access.lan_url !== primaryUrl) {
    accessSubs.push("LAN: " + escapeHtml(access.lan_url));
  }
  if (access.cert_fingerprint) {
    const shortFp = access.cert_fingerprint.slice(0, 23) + "…";
    accessSubs.push('<span title="SHA-256 ' + escapeHtml(access.cert_fingerprint) + '">Cert: <code>' + escapeHtml(shortFp) + '</code></span>');
  }
  if (!accessSubs.length) accessSubs.push('<a href="/cluster">Configure HTTPS</a>');
  document.getElementById("dashSummary").innerHTML =
    statCard("Hub Status", '<span class="status-dot ' + dot + '"></span>' + escapeHtml(status.charAt(0).toUpperCase() + status.slice(1)), hubSub) +
    statCard("Chat App / HTTPS", accessVal, accessSubs.join(" &middot; ")) +
    statCard("Nodes Online", (cluster.nodes_online || 0) + ' <span class="muted" style="font-size:1rem">/ ' + (cluster.nodes_total || 0) + '</span>', '<a href="/cluster">Open Cluster</a>') +
    statCard("Containers", (cluster.containers_running || 0) + ' <span class="muted" style="font-size:1rem">/ ' + (cluster.containers_total || 0) + '</span>', "running") +
    statCard("Deploy Status", '<span style="font-size:1rem">' + deployValue + '</span>', '<a href="/cluster">Details in Cluster</a>');
}

function renderDashCapabilities(hub) {
  const caps = (hub && hub.capabilities) || {};
  const expected = new Set((hub && hub.expected) || []);
  const names = Object.keys(CAPABILITY_LABELS);
  const el = document.getElementById("capStrip");
  if (!hub || hub.available === false) {
    el.innerHTML = '<span class="muted">Hub capability status is not available.</span>';
    return;
  }
  el.innerHTML = names.map(name => {
    const live = caps[name] === true;
    const missing = !live && expected.has(name);
    const dot = live ? "dot-ok" : (missing ? "dot-warn" : "dot-off");
    const title = live ? "live" : (missing ? "expected but missing" : "not configured");
    return '<span class="cap' + (live ? "" : " off") + '" title="' + title + '"><span class="status-dot ' + dot + '"></span>' +
      escapeHtml(CAPABILITY_LABELS[name]) + '</span>';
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
    rows.push(dashLiveRow("RAM", (used / ramTotal) * 100, dashUsedTotal(used, ramTotal), "RAM used / total"));
  } else {
    rows.push(dashLiveRow("RAM", null, '<span class="muted">&mdash;</span>'));
  }

  const diskTotal = liveNumber(hw.disk_total_gb);
  const diskFree = liveNumber(hw.disk_free_gb !== undefined && hw.disk_free_gb !== null ? hw.disk_free_gb
    : (hw.disk_free_mb ? hw.disk_free_mb / 1024 : null));
  if (diskTotal && diskFree !== null) {
    const used = Math.max(0, diskTotal - diskFree);
    rows.push(dashLiveRow("HDD", (used / diskTotal) * 100,
      fmtGb(used) + ' <span class="muted">/ ' + fmtGb(diskTotal) + ' GB</span>', "Disk used / total"));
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
      rows.push(dashLiveRow(vramLabel, (used / total) * 100, dashUsedTotal(used, total), name + ": VRAM used / total"));
    } else {
      rows.push(dashLiveRow(vramLabel, null, '<span class="muted">&mdash;</span>', name));
    }
  });

  const stale = node && !node.online && gpus.length ? '<div class="gpu-live-note muted">GPU values last seen before going offline</div>' : "";
  return '<div class="gpu-live">' + rows.join("") + stale + '</div>';
}

function dashLlmSeen(iso) {
  const d = iso ? new Date(iso) : null;
  if (!d || isNaN(d)) return "-";
  return d.toDateString() === new Date().toDateString()
    ? d.toLocaleTimeString()
    : d.toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
}

function renderDashLlmChart(series) {
  const buckets = Array.isArray(series) ? series : [];
  if (!buckets.length) return "";
  const W = 720, H = 130, left = 30, right = 6, top = 8, bottom = 20;
  const plotW = W - left - right, plotH = H - top - bottom;
  const calls = buckets.map(b => Number(b.calls) || 0);
  const maxCalls = Math.max(1, ...calls);
  const slot = plotW / buckets.length;
  const barW = Math.max(2, slot * 0.7);
  let svg = '<line class="axis" x1="' + left + '" y1="' + (top + plotH) + '" x2="' + (W - right) + '" y2="' + (top + plotH) + '"></line>';
  svg += '<text x="' + (left - 5) + '" y="' + (top + 8) + '" text-anchor="end">' + maxCalls + '</text>';
  svg += '<text x="' + (left - 5) + '" y="' + (top + plotH) + '" text-anchor="end">0</text>';
  buckets.forEach((b, i) => {
    const h = calls[i] / maxCalls * plotH;
    const x = left + i * slot + (slot - barW) / 2;
    const start = b.start ? new Date(b.start) : null;
    const label = start && !isNaN(start) ? start.toLocaleString([], { weekday: "short", hour: "2-digit", minute: "2-digit" }) : "";
    const tokens = Number(b.completion_tokens) || 0;
    svg += '<rect class="bar" x="' + x.toFixed(1) + '" y="' + (top + plotH - h).toFixed(1) + '" width="' + barW.toFixed(1) +
      '" height="' + h.toFixed(1) + '"><title>' + escapeHtml(label) + ': ' + calls[i] + (calls[i] === 1 ? ' call' : ' calls') +
      ', ' + tokens.toLocaleString() + ' completion tokens</title></rect>';
    if (i % 6 === 0 && start && !isNaN(start)) {
      svg += '<text x="' + (left + i * slot + slot / 2).toFixed(1) + '" y="' + (H - 6) + '" text-anchor="middle">' +
        escapeHtml(start.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })) + '</text>';
    }
  });
  const total = calls.reduce((a, c) => a + c, 0);
  return (
    '<div class="llm-live-chart">' +
      '<div class="llm-live-chart-title muted">LLM calls per hour &middot; last 24 hours &middot; ' + total + (total === 1 ? ' call' : ' calls') + '</div>' +
      '<svg viewBox="0 0 ' + W + ' ' + H + '" role="img" aria-label="LLM calls per hour over the last 24 hours">' + svg + '</svg>' +
    '</div>'
  );
}

function renderDashLlmTelemetry(t) {
  const el = document.getElementById("dashLlmLive");
  if (!el) return;
  t = t || {};
  const depth = Number(t.queue_depth) || 0;
  const peak = Number(t.peak_queue_depth) || 0;
  let html = (
    '<div class="llm-live-head">' +
      '<div><div class="stat-label">LLM queue depth</div><div class="stat-value">' + depth + '</div>' +
        '<div class="stat-sub">requests in flight &middot; peak ' + peak + '</div></div>' +
    '</div>'
  );
  const models = Array.isArray(t.models) ? t.models : [];
  if (!models.length) {
    html += '<p class="muted">No LLM inferences in the last 24 hours. Tokens per second appear here after the first reply.</p>';
  } else {
    html += '<table class="svc-table"><thead><tr><th>Model</th><th>Machine</th><th>Tokens/s (last)</th><th>Tokens/s (avg)</th><th>Calls</th><th>In flight</th><th>Last seen</th></tr></thead><tbody>' +
      models.map(m => {
        return (
          '<tr>' +
            '<td>' + escapeHtml(m.model || "unknown") + '</td>' +
            '<td>' + (m.host ? escapeHtml(m.host) : '<span class="muted">&mdash;</span>') + '</td>' +
            '<td>' + (Number(m.tokens_per_sec) || 0).toFixed(1) + '</td>' +
            '<td>' + (Number(m.avg_tokens_per_sec) || 0).toFixed(1) + '</td>' +
            '<td>' + (Number(m.samples) || 0) + '</td>' +
            '<td>' + (Number(m.in_flight) || 0) + '</td>' +
            '<td class="muted">' + escapeHtml(dashLlmSeen(m.last_seen)) + '</td>' +
          '</tr>'
        );
      }).join("") +
      '</tbody></table>' +
      '<div class="stat-sub">Average over the last ' + Math.round((Number(t.window_seconds) || 86400) / 3600) + ' hours.</div>';
  }
  html += renderDashLlmChart(t.series);
  el.innerHTML = html;
}

function renderDashNodes(nodes, gpuTelemetry) {
  const grid = document.getElementById("dashNodeGrid");
  if (!nodes.length) {
    grid.innerHTML = '<p class="muted">No paired nodes yet. <a class="manage-link" href="/cluster">Pair a node in Cluster</a>.</p>';
    return;
  }
  if (hasSelectionInside(grid)) return;
  const deployLogScroll = {};
  grid.querySelectorAll("pre.deploy-log").forEach(pre => {
    deployLogScroll[pre.getAttribute("data-deploy-log-pre")] = pre.scrollTop;
  });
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
          '<div>' + deployBadge(n) + runtimeBadge(n) + '</div>' +
        '</div>' +
        '<div class="meta-line">' +
          '<span class="' + (n.online ? 'txt-ok' : 'txt-err') + '">' + escapeHtml(n.online ? "Online" : "Offline") + '</span> &middot; ' + escapeHtml(n.mode || "") +
          (n.agent_version ? " · v" + escapeHtml(n.agent_version) : "") +
          (n.agent_update_pending ? ' &middot; <span style="color:#fbbf24">update to ' + escapeHtml(dashAgentVersion(n.agent_update_pending)) + ' queued</span>' : "") +
        '</div>' +
        renderDashDeployStrip(n) +
        '<div class="role-pills">' + renderDashRolePills(roles) + '</div>' +
        '<div class="meta-line">' + fmtDashContainers(n.containers) + '</div>' +
        renderDashLive(n, gpuTelemetry) +
        (n.last_error ? '<div class="msg err">' + escapeHtml(n.last_error) + '</div>' : '') +
        '<div style="margin-top:.4rem"><a class="manage-link" href="/cluster">Manage in Cluster</a></div>' +
      '</div>'
    );
  }).join("");
  grid.querySelectorAll("pre.deploy-log").forEach(pre => {
    const key = pre.getAttribute("data-deploy-log-pre");
    pre.scrollTop = (key in deployLogScroll) ? deployLogScroll[key] : pre.scrollHeight;
  });
  updateDeployElapsed();
}

function renderDashServices(services, models) {
  const el = document.getElementById("dashServiceTable");
  const rows = (services || []).map(s => {
    const modelText = (s.models || []).length
      ? s.models.map(m => '<span class="muted">' + escapeHtml(MODEL_SLOT_LABELS[m.slot] || m.slot) + ':</span> ' + escapeHtml(m.id || "-")).join("<br>")
      : '<span class="muted">&mdash;</span>';
    const host = s.node_id
      ? '<span class="status-dot ' + (s.node_online ? "dot-ok" : "dot-offline") + '"></span>' + escapeHtml(s.hostname || s.node_id)
      : '<span class="muted">not assigned</span>';
    return (
      '<tr>' +
        '<td><span class="role-dot" style="background:' + roleColor(s.role) + '"></span>' + escapeHtml(s.label || s.role) + '</td>' +
        '<td>' + host + '</td>' +
        '<td>' + modelText + '</td>' +
      '</tr>'
    );
  }).join("");
  if (!rows) {
    el.innerHTML = '<p class="muted">No services enabled yet. <a class="manage-link" href="/cluster">Set up services in Cluster</a>.</p>';
    return;
  }
  el.innerHTML = '<table class="svc-table"><thead><tr><th>Service</th><th>Node</th><th>Model</th></tr></thead><tbody>' + rows + '</tbody></table>';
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
    el.innerHTML = '<p class="muted">Hub activity data is not available.</p>';
    return;
  }
  const mem = stats.memory || {};
  const memValue = (mem.summarized || 0) + ' <span class="muted" style="font-size:.9rem">/ ' + (mem.conversations || 0) + '</span>';
  const memSub = "summarized · " + (mem.missing || 0) + " missing · " + (mem.stale || 0) + " stale" +
    (mem.without_vector ? " · " + mem.without_vector + " without vector" : "");
  el.innerHTML =
    activityItem("Users", stats.users || 0) +
    activityItem("Active users", stats.active_users || 0, "last 24h") +
    activityItem("Running agent jobs", stats.running_agent_jobs || 0) +
    activityItem("Cameras", (stats.cameras_online || 0) + ' <span class="muted" style="font-size:.9rem">/ ' + (stats.cameras || 0) + '</span>', "online") +
    activityItem("Memory summaries", memValue, memSub);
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
  renderDashLlmTelemetry(data.llm_telemetry);
  renderDashServices(data.services || [], data.models || {});
  renderDashActivity(data.stats || {});
}

async function loadDashboard() {
  if (dashLoading) return;
  dashLoading = true;
  const errBox = document.getElementById("dashError");
  try {
    const data = await apiFetch("/api/dashboard");
    showApp();
    errBox.classList.add("hidden");
    renderDashboard(data);
  } catch (err) {
    if (err.message !== "Unauthorized") {
      errBox.classList.remove("hidden");
      errBox.textContent = "Could not load dashboard: " + err.message;
    }
  } finally {
    dashLoading = false;
  }
}

trackDeployLogToggles("dashNodeGrid");
window.onHubLogin = loadDashboard;
setInterval(() => { if (getToken() && !document.hidden) loadDashboard(); }, 3000);
document.addEventListener("visibilitychange", () => { if (!document.hidden && getToken()) loadDashboard(); });
setInterval(updateDeployElapsed, 1000);
"""

    def __init__(self, shell: HubShell | None = None) -> None:
        self._shell = shell or HubShell()

    def render(self, cluster_name: str = "") -> str:
        return self._shell.render(
            active="dashboard",
            title="Dashboard",
            cluster_name=cluster_name,
            content=self._CONTENT,
            styles=self._STYLES,
            script=self._SCRIPT,
        )
