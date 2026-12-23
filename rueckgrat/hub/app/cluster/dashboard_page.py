from __future__ import annotations

from .hub_shell import HubShell


class DashboardPage:
    """Renders the read-only Hub Management Dashboard sub-site (live overview of hub, nodes, services and activity)."""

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
  .gpu-live { margin-top: .55rem; display: grid; gap: .35rem; }
  .gpu-live-row { display: grid; grid-template-columns: minmax(70px, 1.2fr) 1fr minmax(90px, auto); gap: .5rem; align-items: center; font-size: .82rem; }
  .gpu-live-name { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .gpu-bar { height: 7px; border-radius: 4px; background: var(--panel-alt); border: 1px solid var(--border); overflow: hidden; }
  .gpu-bar > span { display: block; height: 100%; background: var(--accent); }
  .gpu-bar > span.hot { background: #f59e0b; }
  .gpu-live-val { text-align: right; font-variant-numeric: tabular-nums; }
  .llm-live-head { display: flex; gap: 1.5rem; flex-wrap: wrap; margin-bottom: .8rem; }
  .section-head { display: flex; justify-content: space-between; align-items: baseline; gap: .75rem; flex-wrap: wrap; }
  .section-head h2 { margin-bottom: .9rem; }
  .update-notice {
    display: flex; flex-direction: column; gap: .45rem;
    border: 1px solid #6b4f12; background: rgba(245, 158, 11, .08);
    border-radius: 10px; padding: .7rem 1rem; margin-bottom: 1rem; font-size: .9rem;
  }
  .update-notice a { color: var(--accent); text-decoration: none; }
  .update-notice a:hover { text-decoration: underline; }
  .agent-status { font-size: .88rem; margin: -.4rem 0 .8rem; }
  .agent-status .status-dot { margin-right: .45rem; }
  .update-line { display: flex; align-items: center; justify-content: flex-end; gap: .6rem; margin: -.6rem 0 1rem; font-size: .8rem; }
  .update-line button { font-size: .78rem; padding: .2rem .6rem; }
  @media (max-width: 900px) {
    .dash-node-grid { grid-template-columns: 1fr; }
  }
"""

    _CONTENT = r"""    <div id="dashError" class="msg err hidden"></div>

    <div id="dashUpdates" class="update-notice hidden"></div>
    <div class="update-line">
      <span id="dashUpdatesChecked" class="muted"></span>
      <button type="button" id="dashCheckUpdates" class="secondary" onclick="checkDashUpdates()">Check for updates</button>
    </div>

    <div id="dashSummary" class="stat-grid">
      <div class="stat-card"><div class="stat-label">Hub Status</div><div class="stat-value muted">Loading...</div></div>
    </div>

    <section id="dashCapabilities">
      <h2>Capabilities</h2>
      <div id="capStrip" class="cap-strip"><span class="muted">Loading...</span></div>
      <div id="dashSimulatedOffline" class="hidden" style="margin-top:.6rem"><span class="cap" style="color:#fbbf24;border-color:#6b4f12" title="Debug Tools: Offline Simulation"><span class="status-dot dot-warn"></span>Simulated offline is on: the hub acts as if there were no internet</span></div>
      <div id="dashNomad" class="muted" style="margin-top:.6rem;font-size:.9rem"></div>
    </section>

    <section id="dashNodes">
      <div class="section-head">
        <h2>Paired Nodes</h2>
        <a class="manage-link" href="/cluster">Manage in Cluster</a>
      </div>
      <div id="dashAgentStatus" class="agent-status"><span class="muted">Loading agent status...</span></div>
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
      <h2>Hub Activity &amp; Maintenance</h2>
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
  library: "Library",
  offline_map: "Offline map",
};

const MODEL_SLOT_LABELS = {
  llama: "Primary LLM",
  instruct_llama: "Instruct",
  tts: "TTS",
  image_sfw: "Image SFW",
  image_nsfw: "Image NSFW",
};

let dashData = null;
let dashRoleEstimates = {};
let dashLoading = false;

function fmtGb(v) { return (Number(v) || 0).toFixed(1); }

function dashNodeVramGb(n) {
  const gpus = (n.hardware && Array.isArray(n.hardware.gpus)) ? n.hardware.gpus : [];
  return gpus.reduce((sum, g) => sum + ((g.vram_total_mb || g.vram_mb || 0) / 1024), 0);
}

function dashNodeRamGb(n) {
  const hw = n.hardware || {};
  return (hw.ram_total_mb || hw.memory_total_mb || 0) / 1024;
}

function dashNodeDiskFreeGb(n) {
  const hw = n.hardware || {};
  return hw.disk_free_gb || (hw.disk_free_mb ? hw.disk_free_mb / 1024 : 0);
}

function dashNodeRoles(n) {
  const roles = Array.isArray(n.roles) ? n.roles.slice() : [];
  if (n.mode === "hub" && !roles.includes("hub")) roles.unshift("hub");
  return roles;
}

function dashUsageRow(label, used, total, isVram, roles, key) {
  const over = (total > 0 && used > total) || (total === 0 && used > 0);
  const denom = over ? used : (total > 0 ? total : 1);
  const segs = Array.from(new Set(roles)).map(r => {
    const val = (dashRoleEstimates[r] && dashRoleEstimates[r][key]) || 0;
    if (val <= 0) return "";
    const pct = Math.min(100, (val / denom) * 100);
    const tip = escapeHtml(r + ": " + fmtGb(val) + " GB " + label);
    return '<div class="usage-seg" style="width:' + pct.toFixed(2) + '%;background:' + roleColor(r) + '" title="' + tip + '"></div>';
  }).join("");
  const totalText = total > 0 ? fmtGb(total) + " GB" : (isVram ? "no GPU" : "?");
  return (
    '<div class="usage-row">' +
      '<span class="usage-label">' + label + '</span>' +
      '<div class="usage-track' + (over ? ' over' : '') + '">' + segs + '</div>' +
      '<span class="usage-value' + (over ? ' over' : '') + '">' + fmtGb(used) + ' / ' + totalText + '</span>' +
    '</div>'
  );
}

function renderDashUsage(n) {
  const roles = dashNodeRoles(n);
  let ram = 0, vram = 0, disk = 0;
  Array.from(new Set(roles)).forEach(r => {
    const e = dashRoleEstimates[r];
    if (!e) return;
    ram += e.ram_gb || 0;
    vram += e.vram_gb || 0;
    disk += e.disk_gb || 0;
  });
  return (
    '<div class="usage">' +
      dashUsageRow("RAM", ram, dashNodeRamGb(n), false, roles, "ram_gb") +
      dashUsageRow("VRAM", vram, dashNodeVramGb(n), true, roles, "vram_gb") +
      dashUsageRow("HDD", disk, dashNodeDiskFreeGb(n), false, roles, "disk_gb") +
    '</div>'
  );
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
  const text = status === "Pending" && n.desired_revision ? ("Pending " + n.desired_revision) : status;
  return '<span class="' + cls + '">' + escapeHtml(text) + '</span>';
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

function renderDashDeployStrip(n, openLogs) {
  const status = n.deploy_status || (n.synced ? "Synced" : "Pending");
  if (status === "Synced") return "";
  const d = n.deploy || {};
  const nid = escapeHtml(n.node_id);
  const failed = status === "Failed";
  const canceled = status === "Canceled";
  const canceling = status === "Canceling\u2026";
  const target = d.target_revision || n.desired_revision || "";
  let message = d.message || "";
  if (status === "Pending") message = "Waiting for the node to pick up " + (n.desired_revision || "the new revision");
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
  return (
    '<div class="' + cls + '">' +
      '<div class="deploy-head">' +
        (target ? '<span class="muted">' + escapeHtml(target) + '</span>' : '') +
        (started ? '<span class="muted deploy-elapsed" data-started="' + escapeHtml(started) + '"></span>' : '') +
        (message ? '<span class="muted">' + ((target || started) ? '&middot; ' : '') + escapeHtml(message) + '</span>' : '') +
      '</div>' +
      '<div class="deploy-bar"><span></span></div>' +
      (showLog
        ? '<details data-deploy-log="' + nid + '"' + (openLogs.has(n.node_id) ? " open" : "") + '>' +
            '<summary>Deploy log</summary>' +
            '<pre class="deploy-log">' + escapeHtml(lines.join("\n")) + '</pre>' +
          '</details>'
        : '') +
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

function dashAgentVersion(v) {
  v = String(v || "").trim();
  return v ? ("v" + v.replace(/^v/, "")) : "an unknown version";
}

function renderDashAgentStatus(data, ag) {
  // #330 always shows the agents' status above the Paired Nodes, whether or not an update is available
  const el = document.getElementById("dashAgentStatus");
  if (!el) return;
  const nodes = Array.isArray(data.nodes) ? data.nodes : [];
  if (!nodes.length) {
    el.innerHTML = '<span class="status-dot dot-off"></span><span class="muted">No paired agents yet</span>';
    return;
  }
  const name = n => escapeHtml(n.hostname || n.node_id);
  const outdatedIds = new Set((Array.isArray(ag.outdated_nodes) ? ag.outdated_nodes : []).map(n => n.node_id));
  const outdated = nodes.filter(n => outdatedIds.has(n.node_id));
  const latest = ag.latest_agent_version ? " (latest release " + escapeHtml(dashAgentVersion(ag.latest_agent_version)) + ")" : "";
  const versions = nodes.map(n => dashAgentVersion(n.agent_version));
  const same = versions.every(v => v === versions[0]);
  const count = nodes.length + " agent" + (nodes.length === 1 ? "" : "s");
  const listed = same
    ? (count + " running " + escapeHtml(versions[0]))
    : nodes.map(n => name(n) + " " + escapeHtml(dashAgentVersion(n.agent_version))).join(", ");
  let dot = "dot-off";
  let text = "";
  if (ag.status === "update_available" && outdated.length) {
    dot = "dot-warn";
    text = outdated.length + " node" + (outdated.length === 1 ? "" : "s") +
      " run" + (outdated.length === 1 ? "s" : "") + " a rueckgrat-agent older than the latest GitHub release " +
      escapeHtml(dashAgentVersion(ag.latest_agent_version)) + ": " +
      outdated.map(n => name(n) + " (" + escapeHtml(n.agent_version || "?") + ")").join(", ") +
      ' &middot; <a class="manage-link" href="/cluster">Update agents in Cluster</a>';
  } else if (ag.status === "up_to_date") {
    dot = "dot-ok";
    const unknown = nodes.filter(n => !String(n.agent_version || "").trim()).length;
    text = "All " + count + " " + (nodes.length === 1 ? "is" : "are") + " up to date" + latest;
    if (!same && versions.every(v => v !== "an unknown version")) text = count + " up to date" + latest + ": " +
      nodes.map(n => name(n) + " " + escapeHtml(dashAgentVersion(n.agent_version))).join(", ");
    if (unknown) text += " &middot; " + unknown + " with an unknown version";
  } else {
    let why = "latest release not checked yet";
    if (ag.status === "error") why = "latest release check failed";
    else if (ag.status === "offline") why = "update checks paused while offline";
    else if (ag.status === "unknown") why = "latest release unknown";
    text = listed + ' <span class="muted">(' + why + ')</span>';
  }
  const queued = nodes.filter(n => n.agent_update_pending);
  if (queued.length) {
    text += " &middot; update queued for " +
      queued.map(n => name(n) + " (to " + escapeHtml(dashAgentVersion(n.agent_update_pending)) + ")").join(", ");
  }
  el.innerHTML = '<span class="status-dot ' + dot + '"></span>' + text;
}

function renderDashUpdates(data) {
  const box = document.getElementById("dashUpdates");
  const checked = document.getElementById("dashUpdatesChecked");
  const btn = document.getElementById("dashCheckUpdates");
  if (!box) return;
  let u = data.updates || {};
  if (dashUpdatesOverride && (!u.checked_at || dashUpdatesOverride.checked_at >= u.checked_at)) u = dashUpdatesOverride;
  const src = u.source || {};
  const ag = u.agents || {};
  const lines = [];
  if (src.status === "update_available") {
    lines.push('<div><span class="status-dot dot-warn"></span>The source archive on GitHub changed since the last deploy. ' +
      '<a href="/cluster">Apply &amp; Deploy in Cluster</a> to rebuild hub and nodes from it.</div>');
  } else if (src.status === "error") {
    const detail = src.error ? (" (" + escapeHtml(src.error) + ")") : "";
    const urlPart = src.source_url ? (' <code>' + escapeHtml(src.source_url) + '</code>') : "";
    lines.push('<div><span class="status-dot dot-err"></span>Could not check source archive' + urlPart + detail +
      '. <a href="/cluster">Check the Source URL in Cluster</a>.</div>');
  }
  renderDashAgentStatus(data, ag);
  box.innerHTML = lines.join("");
  box.classList.toggle("hidden", !lines.length);
  let info = "";
  if (u.offline) info = "Update checks paused (offline)";
  else if (dashUpdatesChecking || u.checking) info = "Checking for updates\u2026";
  else if (u.checked_at) {
    const d = new Date(u.checked_at);
    if (!isNaN(d)) info = "Updates checked " + d.toLocaleString();
  }
  checked.textContent = info;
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
      const errBox = document.getElementById("dashError");
      errBox.classList.remove("hidden");
      errBox.textContent = "Could not check for updates: " + err.message;
    }
  } finally {
    dashUpdatesChecking = false;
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

function renderDashNomad(nomad, hub) {
  const el = document.getElementById("dashNomad");
  if (!el) return;
  nomad = nomad || {};
  const caps = (hub && hub.capabilities) || {};
  const url = nomad.hub_url || nomad.url || "";
  if (!nomad.enabled && !url) {
    el.innerHTML = 'NOMAD (Offline Knowledge): <span class="muted">not configured</span> &middot; <a class="manage-link" href="/cluster">Set up in Cluster</a>';
    return;
  }
  const parts = [];
  if (url) {
    parts.push('<a href="' + escapeHtml(url) + '" target="_blank" rel="noopener">' + escapeHtml(url) + '</a>');
  }
  if (nomad.enabled && !nomad.url) parts.push('<span style="color:#eab308">no address</span>');
  if (nomad.library !== null && nomad.library !== undefined) {
    parts.push("library " + (caps.library ? "available" : "not available"));
    parts.push("offline map " + (caps.offline_map ? "available" : "not available"));
  }
  if (nomad.kiwix_url) {
    parts.push('<a href="' + escapeHtml(nomad.kiwix_url) + '" target="_blank" rel="noopener">Kiwix library</a>');
  }
  if (nomad.meilisearch_port && nomad.meilisearch_port !== 8600) parts.push("Meilisearch port " + escapeHtml(String(nomad.meilisearch_port)));
  if (nomad.url && nomad.hub_url && nomad.hub_url.replace(/\/$/, "") !== nomad.url) {
    parts.push('<span style="color:#eab308">hub currently uses ' + escapeHtml(nomad.hub_url) + (nomad.hub_source ? " (" + escapeHtml(nomad.hub_source) + ")" : "") + '</span>');
  }
  el.innerHTML = "NOMAD (Offline Knowledge): " + (parts.join(" &middot; ") || '<span class="muted">configured</span>');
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

function renderDashGpuLive(n, telemetry) {
  const node = (telemetry || []).find(t => t.node_id === n.node_id);
  const gpus = node && Array.isArray(node.gpus) ? node.gpus : [];
  if (!gpus.length) return "";
  const rows = gpus.map(g => {
    const util = g.utilization_pct;
    const utilText = (util === null || util === undefined) ? '<span class="muted">n/a</span>' : Math.round(util) + " %";
    const vram = (g.vram_free_mb === null || g.vram_free_mb === undefined)
      ? '<span class="muted">VRAM n/a</span>'
      : fmtMb(g.vram_free_mb) + ' <span class="muted">free / ' + fmtMb(g.vram_total_mb) + '</span>';
    const usedPct = (g.vram_total_mb > 0 && g.vram_used_mb !== null && g.vram_used_mb !== undefined) ? (g.vram_used_mb / g.vram_total_mb) * 100 : 0;
    return (
      '<div class="gpu-live-row" title="' + escapeHtml(g.name || "GPU") + '">' +
        '<span class="gpu-live-name muted">' + escapeHtml(g.name || "GPU") + '</span>' +
        gpuBar(util) +
        '<span class="gpu-live-val">GPU ' + utilText + '</span>' +
      '</div>' +
      '<div class="gpu-live-row">' +
        '<span class="gpu-live-name muted">VRAM headroom</span>' +
        gpuBar(usedPct) +
        '<span class="gpu-live-val">' + vram + '</span>' +
      '</div>'
    );
  }).join("");
  const stale = node && !node.online ? ' <span class="muted">(last seen before going offline)</span>' : "";
  return '<div class="gpu-live"><div class="stat-label" style="margin-bottom:0">Live GPU' + stale + '</div>' + rows + '</div>';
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
    html += '<p class="muted">No LLM inferences recorded yet. Tokens per second appear here after the first reply.</p>';
  } else {
    html += '<table class="svc-table"><thead><tr><th>Model</th><th>Tokens/s (last)</th><th>Tokens/s (avg)</th><th>Calls</th><th>In flight</th><th>Last seen</th></tr></thead><tbody>' +
      models.map(m => {
        const seen = m.last_seen ? new Date(m.last_seen) : null;
        return (
          '<tr>' +
            '<td>' + escapeHtml(m.model || "unknown") + '</td>' +
            '<td>' + (Number(m.tokens_per_sec) || 0).toFixed(1) + '</td>' +
            '<td>' + (Number(m.avg_tokens_per_sec) || 0).toFixed(1) + '</td>' +
            '<td>' + (Number(m.samples) || 0) + '</td>' +
            '<td>' + (Number(m.in_flight) || 0) + '</td>' +
            '<td class="muted">' + (seen && !isNaN(seen) ? escapeHtml(seen.toLocaleTimeString()) : "-") + '</td>' +
          '</tr>'
        );
      }).join("") +
      '</tbody></table>' +
      '<div class="stat-sub">Average over the last ' + Math.round((Number(t.window_seconds) || 300) / 60) + ' minutes.</div>';
  }
  el.innerHTML = html;
}

function renderDashNodes(nodes, gpuTelemetry) {
  const grid = document.getElementById("dashNodeGrid");
  if (!nodes.length) {
    grid.innerHTML = '<p class="muted">No paired nodes yet. <a class="manage-link" href="/cluster">Pair a node in Cluster</a>.</p>';
    return;
  }
  const openLogs = new Set(
    Array.from(grid.querySelectorAll("details[data-deploy-log]")).filter(d => d.open).map(d => d.getAttribute("data-deploy-log"))
  );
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
          '<div>' + deployBadge(n) + '</div>' +
        '</div>' +
        '<div class="meta-line">' +
          '<span class="' + (n.online ? 'txt-ok' : 'txt-err') + '">' + escapeHtml(n.online ? "Online" : "Offline") + '</span> &middot; ' + escapeHtml(n.mode || "") +
          (n.agent_version ? " · v" + escapeHtml(n.agent_version) : "") +
          (n.agent_update_pending ? ' &middot; <span style="color:#fbbf24">update to ' + escapeHtml(dashAgentVersion(n.agent_update_pending)) + ' queued</span>' : "") +
          ' &middot; rev ' + escapeHtml(n.applied_revision || "-") +
        '</div>' +
        renderDashDeployStrip(n, openLogs) +
        '<div class="role-pills">' + renderDashRolePills(roles) + '</div>' +
        '<div class="meta-line">' + fmtDashContainers(n.containers) + '</div>' +
        renderDashUsage(n) +
        renderDashGpuLive(n, gpuTelemetry) +
        (n.last_error ? '<div class="msg err">' + escapeHtml(n.last_error) + '</div>' : '') +
        '<div style="margin-top:.4rem"><a class="manage-link" href="/cluster">Manage in Cluster</a></div>' +
      '</div>'
    );
  }).join("");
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
    activityItem("Active users", stats.active_last_10min || 0, "last 10 min") +
    activityItem("Running agent jobs", stats.running_agent_jobs || 0) +
    activityItem("Cameras", stats.cameras || 0) +
    activityItem("Memory summaries", memValue, memSub);
}

function renderDashboard(data) {
  dashData = data;
  dashRoleEstimates = data.role_estimates || {};
  const cname = (data.cluster && data.cluster.name) || "";
  document.getElementById("headerCluster").textContent = cname ? ("· " + cname) : "";
  document.title = cname ? ("Rückgrat · Dashboard (" + cname + ")") : "Rückgrat · Dashboard";
  renderDashUpdates(data);
  renderDashSummary(data);
  renderDashCapabilities(data.hub || {});
  const simulated = document.getElementById("dashSimulatedOffline");
  if (simulated) simulated.classList.toggle("hidden", !data.simulate_offline);
  renderDashNomad(data.nomad || {}, data.hub || {});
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
