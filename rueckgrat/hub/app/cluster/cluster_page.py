from __future__ import annotations

from .hub_shell import HubShell


class ClusterPage:
    """Renders the Hub Cluster / Nodes management sub-site inside the shared Hub Management shell."""

    _CONTENT = r"""    <div class="tabs" role="tablist">
      <button id="tabNodesBtn" class="active" type="button" role="tab" onclick="showTab('nodes')">Nodes</button>
      <button id="tabAdvancedBtn" type="button" role="tab" onclick="showTab('advanced')">Advanced</button>
    </div>

    <div id="tabAdvanced" class="hidden">
    <section>
      <h2>Cluster Settings</h2>
      <form id="settingsForm">
        <div class="grid">
          <label class="field">Default Source URL or checkout path
            <input id="setSourceUrl" placeholder="https://github.com/tanzfisch/Rueckgrat/archive/refs/heads/master.tar.gz">
          </label>
          <label class="field">Local source node
            <select id="setLocalSourceNodeId"></select>
          </label>
          <label class="field">Local source directory (optional)
            <div class="row" style="gap:.4rem;align-items:center">
              <input id="setLocalSourceDir" placeholder="/path/to/Rueckgrat" style="flex:1">
              <button id="clearLocalSourceBtn" type="button" class="secondary hidden" onclick="clearLocalSourceDir()">Clear</button>
            </div>
          </label>
        </div>
        <div id="localSourceBadge" class="msg ok hidden" style="margin-top:.5rem"></div>
        <h2 style="margin-top:1.1rem">Agent self-update</h2>
        <div class="row" style="margin-top:.6rem;gap:.6rem;align-items:center">
          <span class="muted">Agents install the latest R&uuml;ckgrat release from GitHub (binary and SHA-256 picked per node architecture).</span>
          <button id="updateAllAgentsBtn" type="button" class="secondary" onclick="updateAgents()">Update all agents</button>
          <span id="agentUpdateMsg" class="msg" style="margin:0"></span>
        </div>
        <details class="adv-group">
          <summary>Hub &amp; Access</summary>
          <div class="adv-grid adv-grid-access">
            <label class="field">Signup mode
              <select id="advSignupMode">
                <option value="open">open</option>
                <option value="invite">invite</option>
              </select>
            </label>
            <label class="field">Hub port
              <input id="advHubPort" type="number" min="1" max="65535" placeholder="14223">
            </label>
            <label class="field">Expose API docs (HUB_DOCS)
              <select id="advHubDocs">
                <option value="false">false</option>
                <option value="true">true</option>
              </select>
            </label>
            <label class="field field-span2">Local web fetch allowlist (HUB_FETCH_ALLOW)
              <input id="advHubFetchAllow" placeholder="Public only when blank (e.g. 192.168.2.0/24, private)" title="Blank: the hub may fetch public websites only; local/LAN, loopback and link-local targets are blocked. Comma-separated IPs or CIDRs (e.g. 192.168.2.0/24, 127.0.0.1), exact host names (e.g. nas.local), or private (all private/LAN ranges) open those local targets.">
            </label>
            <label class="field">Hugging Face token (HF_TOKEN)
              <input id="advHfToken" type="password" autocomplete="new-password" placeholder="Optional gated model token">
            </label>
          </div>
          <div class="adv-check">
            <label class="adv-check-row" for="advAllowInternetHubManager">
              <input id="advAllowInternetHubManager" type="checkbox">
              <span>Allow Hub Management from the internet</span>
              <span id="internetHubManagerMsg" class="msg autosave-msg" style="margin:0"></span>
            </label>
            <span class="muted adv-check-help">Off by default (LAN only). Turn on only if you intentionally want to reach Hub Management through your tunnel or public hostname.</span>
          </div>
        </details>

        <details class="adv-group">
          <summary>HTTPS / Caddy</summary>
          <div class="adv-grid">
            <label class="field">Caddy HTTPS proxy
              <select id="advCaddyEnabled">
                <option value="true">true</option>
                <option value="false">false</option>
              </select>
            </label>
            <label class="field">Caddy HTTPS port (not 8443)
              <input id="advCaddyHttpsPort" type="number" min="1" max="65535" placeholder="443">
            </label>
            <label class="field">Caddy HTTP port
              <input id="advCaddyHttpPort" type="number" min="1" max="65535" placeholder="80">
            </label>
            <label class="field">Hub hostname (HUB_HOST)
              <input id="advCaddyHost" placeholder="rueckgrat.hub">
            </label>
            <label class="field" style="grid-column:1 / -1">Extra LAN hosts / IPs for Caddy &amp; TLS cert
              <input id="advCaddyExtraHosts" placeholder="Optional comma-separated hostnames or IPs (e.g. 192.168.2.39, hub.lan)">
            </label>
            <label class="field" style="grid-column:1 / -1">Caddy certificate SHA-256 fingerprint
              <input id="advCaddyFingerprint" readonly placeholder="Generated automatically on first Hub render">
            </label>
          </div>
        </details>

        <details class="adv-group">
          <summary>Maintenance &amp; Tasks</summary>
          <div class="adv-grid">
            <label class="field">Maintenance start (HH:MM)
              <input id="advMaintStart" placeholder="02:00">
            </label>
            <label class="field">Maintenance end (HH:MM)
              <input id="advMaintEnd" placeholder="05:00">
            </label>
            <label class="field">Nightly batch size
              <input id="advMaintBatch" type="number" min="1" placeholder="50">
            </label>
            <label class="field">Daytime interval (min, 0=off)
              <input id="advMaintInterval" type="number" min="0" placeholder="15">
            </label>
            <label class="field">Daytime small batch
              <input id="advMaintSmallBatch" type="number" min="1" placeholder="10">
            </label>
            <label class="field">Max open tasks per user
              <input id="advTasksMax" type="number" min="1" placeholder="20">
            </label>
            <label class="field">Min task repeat interval (min)
              <input id="advTasksMinInterval" type="number" min="1" placeholder="15">
            </label>
          </div>
        </details>

        <details class="adv-group">
          <summary>File Sharing</summary>
          <div class="adv-grid">
            <label class="field">File share kind
              <select id="advFileShare">
                <option value="none">none</option>
                <option value="webdav">webdav</option>
                <option value="smb">smb</option>
              </select>
            </label>
            <label class="field">SMB port
              <input id="advSmbPort" type="number" min="1" max="65535" placeholder="445">
            </label>
            <label class="field" style="grid-column:1 / -1">File share exclude patterns
              <input id="advFileShareExclude" placeholder=".venv,venv,__pycache__,node_modules,...">
            </label>
          </div>
        </details>

        <details class="adv-group">
          <summary>Jobs</summary>
          <div class="adv-grid">
            <label class="field">Job worker max calls
              <input id="advJobCalls" type="number" min="1" placeholder="1000">
            </label>
            <label class="field">Job worker max minutes
              <input id="advJobMinutes" type="number" min="1" placeholder="480">
            </label>
            <label class="field">Job worker JSON mode
              <select id="advJobJson">
                <option value="true">true</option>
                <option value="false">false</option>
              </select>
            </label>
          </div>
        </details>

        <details class="adv-group">
          <summary>Sandbox</summary>
          <div class="adv-grid">
            <label class="field">Sandbox runtime
              <input id="advSandboxRuntime" placeholder="runsc">
            </label>
            <label class="field">Sandbox idle minutes
              <input id="advSandboxIdle" type="number" min="1" placeholder="1440">
            </label>
            <label class="field">Sandbox backup max MB (0=off)
              <input id="advSandboxBackupMb" type="number" min="0" placeholder="0">
            </label>
          </div>
        </details>

        <details class="adv-group">
          <summary>Project Indexing</summary>
          <div class="adv-grid">
            <label class="field">Max indexed file size (KB)
              <input id="advIndexMaxKb" type="number" min="1" placeholder="256" title="Project files larger than this are skipped when the project index is built (HUB_INDEX_MAX_KB).">
            </label>
          </div>
        </details>

        <details class="adv-group">
          <summary>Cameras</summary>
          <div class="adv-grid">
            <label class="field">Camera event retention (days)
              <input id="advCamEventDays" type="number" min="1" placeholder="14">
            </label>
            <label class="field">Camera detection
              <select id="advCamDetection">
                <option value="true">true</option>
                <option value="false">false</option>
              </select>
            </label>
            <label class="field">go2rtc API port
              <input id="advGo2rtcPort" type="number" min="1" max="65535" placeholder="1984">
            </label>
          </div>
        </details>

        <div class="row" style="margin-top:.9rem">
          <span id="settingsMsg" class="msg autosave-msg" style="margin:0"></span>
        </div>
      </form>
    </section>
    </div>

    <div id="tabNodes">
    <section>
      <h2>Add / Discovered Nodes</h2>
      <form id="probeForm" class="row" style="margin-bottom:.9rem">
        <input id="probeUrl" style="flex:1;min-width:240px" placeholder="Add host by IP:port (e.g. 192.168.2.177:8443)" required>
        <button type="submit" class="secondary">Probe host</button>
        <button type="button" id="searchExistingBtn" class="secondary">Search for existing nodes</button>
      </form>
      <div id="probeResult"></div>
      <div id="peersList"><p class="muted">No unpaired LAN nodes discovered yet.</p></div>
      <div id="existingPeersList"></div>
      <div id="pairMsg" class="msg"></div>
    </section>

    <section id="setupSection">
      <h2>Cluster Setup</h2>
      <p class="muted setup-intro">Choose what R&uuml;ckgrat should do and tick the individual services underneath. Use Auto-suggest to place each service on a node that has room for it, or pick the node yourself on the right.</p>
      <div class="row" style="gap:.5rem;align-items:flex-end;margin-bottom:.9rem">
        <label class="field">Cluster name
          <input id="setClusterName" placeholder="production">
        </label>
        <span id="clusterNameMsg" class="msg autosave-msg" style="margin:0"></span>
      </div>
      <div id="setupFeatures"><p class="muted">Loading features...</p></div>
      <div id="setupNomad" class="nomad-setup" style="margin-top:.9rem;padding:.7rem .9rem;border:1px solid var(--border, #334155);border-radius:8px">
        <div class="row" style="gap:.5rem;align-items:center">
          <input type="checkbox" id="nomadEnabled" style="width:auto">
          <label for="nomadEnabled" style="font-weight:600">NOMAD (Offline Knowledge)</label>
          <span class="muted" style="font-size:.85rem">Project NOMAD is installed separately; R&uuml;ckgrat only connects to it (offline library &amp; map without internet).</span>
        </div>
        <div id="nomadFields" class="nomad-fields hidden">
          <label class="field nomad-url-field">NOMAD host / URL
            <input id="nomadUrl" placeholder="192.168.2.158 or http://192.168.2.158:8080">
          </label>
          <label class="field nomad-port-field">Meilisearch port
            <input id="nomadMeiliPort" type="number" min="1" max="65535" placeholder="8600">
          </label>
          <div class="field" style="grid-column:1 / -1"><span id="nomadResolved" class="muted" style="font-size:.85rem"></span></div>
        </div>
      </div>
      <div id="setupCloudflare" class="nomad-setup" style="margin-top:.9rem;padding:.7rem .9rem;border:1px solid var(--border, #334155);border-radius:8px">
        <div class="row" style="gap:.5rem;align-items:center">
          <input type="checkbox" id="advCfEnabled" style="width:auto">
          <label for="advCfEnabled" style="font-weight:600">Cloudflare Tunnel</label>
          <span class="muted" style="font-size:.85rem">Reach the Hub from the internet through a Cloudflare tunnel (cloudflared), without opening ports on the router.</span>
        </div>
        <div id="cfFields" class="nomad-fields hidden">
          <label class="field cf-host-field">Public hostname
            <input id="advCfHostname" placeholder="Optional, e.g. hub.example.com">
          </label>
          <label class="field cf-addr-field">Run on node
            <select id="advCfNodeId"><option value="">Hub</option></select>
          </label>
          <label class="field cf-token-field">Tunnel token
            <input id="advCfToken" type="password" autocomplete="new-password" placeholder="Optional Cloudflare tunnel token">
          </label>
        </div>
      </div>
      <div class="row" style="margin-top:.9rem">
        <button id="setupSuggestBtn" type="button" class="secondary">Auto-suggest</button>
        <button id="setupApplyBtn" type="button">Apply &amp; Deploy</button>
        <span id="setupMsg" class="msg" style="margin:0"></span>
      </div>
      <div id="hfTokenNotice" class="msg hidden" style="margin-top:.6rem;color:#eab308"></div>
    </section>

    <section>
      <div class="node-head" style="margin-bottom:.8rem">
        <h2 style="margin:0">Paired Nodes</h2>
        <button id="refreshBtn" type="button" class="secondary">Refresh</button>
      </div>
      <div id="nodesList"><p class="muted">Loading nodes...</p></div>
    </section>

    <section id="backupSection">
      <h2>Backup &amp; Restore</h2>
      <p class="muted">Export the cluster settings, selected models, NOMAD and per-node settings as a JSON file, or import such a file. Importing saves the settings on the Hub without deploying; review them and click Apply &amp; Deploy to push them to the nodes.</p>
      <div class="row" style="gap:.6rem;align-items:center">
        <button id="exportSettingsBtn" type="button" class="secondary">Export settings</button>
        <label class="row" style="gap:.4rem;margin:0"><input id="exportIncludeSecrets" type="checkbox" style="width:auto"> Include secrets (HF token, Cloudflare tunnel token)</label>
        <button id="importSettingsBtn" type="button" class="secondary">Import settings</button>
        <input id="importSettingsFile" type="file" accept=".json,application/json" class="hidden">
      </div>
      <div id="backupMsg" class="msg"></div>
    </section>
    </div>
"""

    _SCRIPT = r"""function fmtHardware(hw) {
  if (!hw || !Object.keys(hw).length) return "Hardware pending first heartbeat";
  const parts = [];
  if (hw.cpu_cores) parts.push(hw.cpu_cores + " CPU");
  const ramMb = hw.ram_total_mb || hw.memory_total_mb || 0;
  if (ramMb) parts.push((ramMb / 1024).toFixed(1) + " GB RAM");
  const diskFreeGb = hw.disk_free_gb || (hw.disk_free_mb ? hw.disk_free_mb / 1024 : 0);
  if (diskFreeGb) parts.push(Math.round(diskFreeGb) + " GB free");
  if (Array.isArray(hw.gpus) && hw.gpus.length) {
    parts.push(hw.gpus.map(g => {
      const vramMb = g.vram_total_mb || g.vram_mb || 0;
      return g.name + (vramMb ? " (" + Math.round(vramMb / 1024) + " GB)" : "");
    }).join(", "));
  }
  return parts.join(" · ") || "No hardware data";
}

function fmtContainers(list) {
  if (!Array.isArray(list) || !list.length) return "No containers reported";
  return list.map(c => (c.name || c.service || "?") + ": " + (c.state || c.status || "unknown")).join(" · ");
}

function showTab(name) {
  const advanced = name === "advanced";
  document.getElementById("tabNodes").classList.toggle("hidden", advanced);
  document.getElementById("tabAdvanced").classList.toggle("hidden", !advanced);
  document.getElementById("tabNodesBtn").classList.toggle("active", !advanced);
  document.getElementById("tabAdvancedBtn").classList.toggle("active", advanced);
}

let settingsDirty = false;
let clusterNameDirty = false;
// subtle inline auto-save feedback: "Saving…" -> "Saved", which fades out; errors stay until the next save
const autosaveFadeTimers = new Map();
function showAutosaveMsg(msgId, text, kind) {
  const msg = document.getElementById(msgId);
  if (!msg) return;
  clearTimeout(autosaveFadeTimers.get(msgId));
  msg.classList.remove("faded");
  msg.className = "msg autosave-msg" + (kind ? " " + kind : "");
  msg.textContent = text || "";
  if (kind === "ok") {
    autosaveFadeTimers.set(msgId, setTimeout(() => { msg.classList.add("faded"); }, 2000));
  }
}

// one save per kind at a time; the latest requested save runs once more afterwards so the last edit wins
const autosaveJobs = new Map();
function queueAutosave(key, fn) {
  const running = autosaveJobs.get(key);
  const job = (running ? running.catch(() => false) : Promise.resolve()).then(fn);
  const tracked = job.finally(() => { if (autosaveJobs.get(key) === tracked) autosaveJobs.delete(key); });
  autosaveJobs.set(key, tracked);
  return tracked;
}
async function flushAutosaves() {
  await Promise.all(Array.from(autosaveJobs.values()).map(j => j.catch(() => false)));
}

async function putDeferredSettings(body) {
  return apiFetch("/api/cluster/settings", {
    method: "PUT",
    body: JSON.stringify(Object.assign({ defer_deploy: true }, body)),
  });
}

document.getElementById("setClusterName").addEventListener("input", () => { clusterNameDirty = true; });
document.getElementById("setClusterName").addEventListener("change", () => { saveClusterName(); });
document.getElementById("setClusterName").addEventListener("keydown", e => { if (e.key === "Enter") { e.preventDefault(); saveClusterName(); } });

function saveClusterName() {
  return queueAutosave("clusterName", doSaveClusterName);
}

async function doSaveClusterName() {
  const name = document.getElementById("setClusterName").value.trim();
  if (!clusterNameDirty) return true;
  showAutosaveMsg("clusterNameMsg", "Saving\u2026", "");
  try {
    const saved = await putDeferredSettings({ cluster_name: name });
    clusterNameDirty = false;
    const cname = (saved && saved.cluster_name) || name;
    document.getElementById("headerCluster").textContent = cname ? ("\u00b7 " + cname) : "";
    document.title = cname ? ("R\u00fcckgrat \u00b7 Cluster (" + cname + ")") : "R\u00fcckgrat \u00b7 Cluster";
    showAutosaveMsg("clusterNameMsg", "Saved", "ok");
    await loadState();
    return true;
  } catch (err) {
    showAutosaveMsg("clusterNameMsg", err.message, "err");
    return false;
  }
}

async function updateAgents(nodeId) {
  const msg = document.getElementById("agentUpdateMsg");
  if (!nodeId && !confirm("Update the agent on every paired node to the latest GitHub release?")) return;
  try {
    const res = await apiFetch("/api/cluster/agents/update", {
      method: "POST",
      body: JSON.stringify(nodeId ? { node_id: nodeId } : {}),
    });
    const nodes = res.nodes || [];
    const text = nodes.length
      ? ("Agent update to v" + nodes[0].version + " queued for " + nodes.map(n => n.hostname || n.node_id).join(", ") + "; applied on the next heartbeat.")
      : "No paired nodes to update.";
    if (msg) { msg.className = "msg ok"; msg.textContent = text; } else { alert(text); }
  } catch (err) {
    if (msg) { msg.className = "msg err"; msg.textContent = err.message; } else { alert("Agent update failed: " + err.message); }
  }
}
let hfTokenSet = false;

function jumpToHfToken(e) {
  if (e) e.preventDefault();
  showTab("advanced");
  const input = document.getElementById("advHfToken");
  if (!input) return;
  const grp = input.closest("details.adv-group");
  if (grp) grp.open = true;
  input.scrollIntoView({ behavior: "smooth", block: "center" });
  input.focus();
}

function updateHfTokenNotice() {
  const box = document.getElementById("hfTokenNotice");
  if (!box) return;
  if (hfTokenSet) {
    box.classList.add("hidden");
    box.innerHTML = "";
    return;
  }
  const state = readSetupState();
  const chosen = readSelectedModels();
  const gated = [];
  const checkSlot = (role, slot) => {
    if (!(state[role] && state[role].checked)) return;
    const mid = chosen[slot];
    if (!mid) return;
    const item = findModelChoice(slot, mid);
    if (item && item.requires_hf_token && !gated.includes(mid)) gated.push(mid);
  };
  checkSlot("llama", "llama");
  checkSlot("instruct_llama", "instruct_llama");
  checkSlot("tts", "tts");
  checkSlot("image_gen", "image_sfw");
  checkSlot("image_gen", "image_nsfw");
  if (!gated.length) {
    box.classList.add("hidden");
    box.innerHTML = "";
    return;
  }
  box.innerHTML =
    "Gated model selected (" + escapeHtml(gated.join(", ")) + ") requires a Hugging Face token &mdash; " +
    '<a href="#" style="color:inherit;text-decoration:underline" onclick="jumpToHfToken(event)">set HF Token in Cluster Advanced</a>.';
  box.classList.remove("hidden");
}

function renderSettings(s) {
  const cname = s.cluster_name || "";
  document.getElementById("headerCluster").textContent = cname ? ("· " + cname) : "";
  document.title = cname ? ("Rückgrat · Cluster (" + cname + ")") : "Rückgrat · Cluster";
  hfTokenSet = Boolean((s.advanced || {}).hf_token_set);
  updateHfTokenNotice();
  if (settingsDirty || clusterNameDirty || cloudflareDirty || (document.activeElement && (document.activeElement.closest("#settingsForm") || document.activeElement.closest("#setupCloudflare")))) return;
  document.getElementById("setClusterName").value = s.cluster_name || "";
  document.getElementById("setSourceUrl").value = s.default_source_url || "";
  savedLocalSourceNodeId = s.local_source_node_id || "";
  document.getElementById("setLocalSourceDir").value = s.local_source_dir || "";
  const internetHubManager = document.getElementById("advAllowInternetHubManager");
  if (internetHubManager && document.activeElement !== internetHubManager) internetHubManager.checked = s.allow_internet_hub_manager === true;
  renderLocalSourceNodeOptions(currentNodes);
  updateLocalSourceBadge();
  const adv = s.advanced || {};
  const setVal = (id, val) => { const el = document.getElementById(id); if (el) el.value = (val !== undefined && val !== null) ? String(val) : ""; };
  setVal("advSignupMode", adv.signup_mode || "invite");
  setVal("advHubPort", adv.hub_port ?? 14223);
  setVal("advHubDocs", adv.hub_docs || "false");
  setVal("advHubFetchAllow", adv.hub_fetch_allow || "");
  const hfInput = document.getElementById("advHfToken");
  if (hfInput) {
    hfInput.value = "";
    hfInput.placeholder = adv.hf_token_set ? "****************" : "Optional gated model token";
  }
  setVal("advCaddyEnabled", adv.caddy_enabled || "true");
  setVal("advCaddyHttpsPort", adv.caddy_https_port ?? 443);
  setVal("advCaddyHttpPort", adv.caddy_http_port ?? 80);
  setVal("advCaddyHost", adv.caddy_host || "rueckgrat.hub");
  setVal("advCaddyExtraHosts", adv.caddy_extra_hosts || "");
  setVal("advCaddyFingerprint", adv.caddy_cert_fingerprint || "");
  document.getElementById("advCfEnabled").checked = (adv.cloudflare_enabled || "false") === "true";
  updateCloudflareFields();
  setVal("advCfHostname", adv.cloudflare_hostname || "");
  savedCloudflareNodeId = adv.cloudflare_node_id || "";
  renderCloudflareNodeOptions(currentNodes);
  const cfInput = document.getElementById("advCfToken");
  if (cfInput) {
    cfInput.value = "";
    cfInput.placeholder = adv.cloudflare_tunnel_token_set ? "****************" : "Optional Cloudflare tunnel token";
  }
  setVal("advMaintStart", adv.maintenance_start || "02:00");
  setVal("advMaintEnd", adv.maintenance_end || "05:00");
  setVal("advMaintBatch", adv.maintenance_batch ?? 50);
  setVal("advMaintInterval", adv.maintenance_interval ?? 15);
  setVal("advMaintSmallBatch", adv.maintenance_small_batch ?? 10);
  setVal("advTasksMax", adv.tasks_max ?? 20);
  setVal("advTasksMinInterval", adv.tasks_min_interval ?? 15);
  setVal("advFileShare", adv.file_share || "none");
  setVal("advFileShareExclude", adv.file_share_exclude || "");
  setVal("advSmbPort", adv.smb_port ?? 445);
  setVal("advJobCalls", adv.job_worker_calls ?? 1000);
  setVal("advJobMinutes", adv.job_worker_minutes ?? 480);
  setVal("advJobJson", adv.job_worker_json || "true");
  setVal("advSandboxRuntime", adv.sandbox_runtime || "runsc");
  setVal("advSandboxIdle", adv.sandbox_idle_minutes ?? 1440);
  setVal("advSandboxBackupMb", adv.sandbox_backup_max_mb ?? 0);
  setVal("advIndexMaxKb", adv.index_max_kb ?? 256);
  setVal("advCamEventDays", adv.camera_event_days ?? 14);
  setVal("advCamDetection", adv.camera_detection || "true");
  setVal("advGo2rtcPort", adv.go2rtc_api_port ?? 1984);
}

function renderPeerCard(peer, prefix) {
  const url = peer.agent_url || ("https://" + peer.ip + ":" + (peer.port || 8443));
  const idAttr = prefix + "_" + escapeHtml(peer.node_id || url).replace(/[^a-zA-Z0-9_-]/g, "_");
  const isWorker = peer.mode === "worker";
  const clusterNote = isWorker
    ? ' <span class="muted">(already configured' + (peer.cluster_name ? ' &middot; cluster ' + escapeHtml(peer.cluster_name) : '') + ')</span>'
    : '';
  const actions = isWorker
    ? '<button type="button" data-pair-url="' + escapeHtml(url) + '">Reconnect</button>'
    : '<input id="code_' + idAttr + '" style="width:120px" placeholder="6-digit code" maxlength="12">' +
      '<button type="button" data-pair-url="' + escapeHtml(url) + '" data-code-input="code_' + idAttr + '">Approve &amp; Pair</button>';
  return (
    '<div class="peer-row">' +
      '<div>' +
        '<strong>' + escapeHtml(peer.hostname || peer.node_id || url) + '</strong>' + clusterNote +
        '<div class="muted"><a class="peer-url" href="' + escapeHtml(url) + '" target="_blank" rel="noopener">' + escapeHtml(url) + '</a> &middot; ' + escapeHtml(fmtHardware(peer.hardware)) + '</div>' +
      '</div>' +
      '<div class="row">' + actions + '</div>' +
    '</div>'
  );
}

let existingSearchActive = false;

function renderExistingPeers(peers) {
  const el = document.getElementById("existingPeersList");
  if (!existingSearchActive) {
    el.innerHTML = "";
    return;
  }
  if (!peers.length) {
    el.innerHTML = '<p class="muted" style="margin-top:.6rem">No existing worker nodes found on the LAN.</p>';
    return;
  }
  el.innerHTML =
    '<div class="muted" style="margin:.75rem 0 .35rem;font-weight:600">Existing nodes on the LAN</div>' +
    peers.map(p => renderPeerCard(p, "existing")).join("");
}

function renderPeers(peers) {
  const el = document.getElementById("peersList");
  if (!peers.length) {
    el.innerHTML = '<p class="muted">No unpaired LAN nodes discovered yet.</p>';
    return;
  }
  const active = document.activeElement;
  if (active && active.closest("#peersList") && active.tagName === "INPUT") {
    return;
  }
  const savedCodes = {};
  el.querySelectorAll('input[id^="code_"]').forEach(inp => {
    if (inp.value) savedCodes[inp.id] = inp.value;
  });
  el.innerHTML = peers.map(p => renderPeerCard(p, "lan")).join("");
  Object.keys(savedCodes).forEach(id => {
    const inp = document.getElementById(id);
    if (inp) inp.value = savedCodes[id];
  });
}

const ROLE_DESCRIPTIONS = {
  hub: "Central control plane, database, chat & media API",
  image_gen: "Local image generation (diffusion models)",
  tts: "Text-to-speech voice synthesis",
  stt: "Speech-to-text transcription",
  embedding: "Text embeddings for memory & semantic search",
  decision: "Fast decision and routing model",
  cameras: "IP camera ingestion, detection & alerts (host network)",
  llama: "Primary LLM inference server (llama.cpp)",
  instruct_llama: "Secondary instruct LLM server (llama.cpp)",
};

const dirtyNodes = new Set();
const VALID_ROLE_ORDER = ["hub", "image_gen", "tts", "stt", "embedding", "decision", "cameras", "llama", "instruct_llama"];

let setupDirty = false;
let nomadDirty = false;
let nomadSettings = null;
let serviceSettings = {};
let serviceAdvDirty = false;
const serviceAdvOpen = {};
let setupFeatures = [];
let roleEstimates = {};
let modelChoices = {};
let selectedModels = {};
let sdxlConfigDiskGb = 0;
let estimatesArePlaceholder = true;
let estimatesSource = "placeholder";
let activeRoleAssignments = {};
const setupExpanded = {};
let currentNodes = [];

function nodeVramGb(n) {
  const gpus = (n.hardware && Array.isArray(n.hardware.gpus)) ? n.hardware.gpus : [];
  return gpus.reduce((sum, g) => sum + ((g.vram_total_mb || g.vram_mb || 0) / 1024), 0);
}

function nodeRamGb(n) {
  const hw = n.hardware || {};
  return (hw.ram_total_mb || hw.memory_total_mb || 0) / 1024;
}

function nodeDiskFreeGb(n) {
  const hw = n.hardware || {};
  return hw.disk_free_gb || (hw.disk_free_mb ? hw.disk_free_mb / 1024 : 0);
}

function nodeOptionLabel(n) {
  const vram = nodeVramGb(n);
  return (n.hostname || n.node_id) + (vram > 0 ? " (" + Math.round(vram) + " GB GPU)" : " (no GPU)");
}

function featureServices(f) {
  if (Array.isArray(f.services) && f.services.length) return f.services;
  return (f.roles || []).map(r => ({ id: r, label: r, description: ROLE_DESCRIPTIONS[r] || "" }));
}

function allServiceIds() {
  const ids = [];
  setupFeatures.forEach(f => featureServices(f).forEach(sv => { if (!ids.includes(sv.id)) ids.push(sv.id); }));
  return ids;
}

function serviceLabel(role) {
  for (const f of setupFeatures) {
    const sv = featureServices(f).find(x => x.id === role);
    if (sv) return sv.label;
  }
  return role;
}

function nodeName(nodeId) {
  const n = currentNodes.find(x => x.node_id === nodeId);
  return n ? (n.hostname || n.node_id) : nodeId;
}

function serviceDescription(sv) {
  return ROLE_DESCRIPTIONS[sv.id] || sv.description || "";
}

function findModelChoice(slot, modelId) {
  const list = modelChoices[slot] || [];
  return list.find(m => m.id === modelId) || null;
}

function readSelectedModels() {
  const out = Object.assign({}, selectedModels);
  ["llama", "instruct_llama", "tts", "image_sfw", "image_nsfw"].forEach(slot => {
    const sel = document.getElementById("model_" + slot);
    if (sel && sel.value) out[slot] = sel.value;
  });
  return out;
}

function effectiveRoleEstimates() {
  const out = {};
  Object.keys(roleEstimates).forEach(k => { out[k] = Object.assign({}, roleEstimates[k]); });
  const chosen = readSelectedModels();
  ["llama", "instruct_llama", "tts"].forEach(role => {
    const m = findModelChoice(role, chosen[role]);
    if (m) {
      out[role] = { ram_gb: m.ram_gb || 0, vram_gb: m.vram_gb || 0, disk_gb: m.disk_gb || 0, models: [m.id] };
    }
  });
  const sfw = findModelChoice("image_sfw", chosen.image_sfw);
  const nsfw = findModelChoice("image_nsfw", chosen.image_nsfw);
  const imgList = [];
  if (sfw) imgList.push(sfw);
  if (nsfw && (!sfw || nsfw.id !== sfw.id)) imgList.push(nsfw);
  if (imgList.length) {
    let disk = imgList.reduce((acc, m) => acc + (m.disk_gb || 0), 0);
    if (imgList.some(m => m.needs_sdxl_config) && sdxlConfigDiskGb > 0) disk += sdxlConfigDiskGb;
    const vram = Math.max(...imgList.map(m => m.vram_gb || 0));
    const ram = Math.max(...imgList.map(m => m.ram_gb || 0));
    out.image_gen = {
      ram_gb: Math.round(ram * 100) / 100,
      vram_gb: Math.round(vram * 100) / 100,
      disk_gb: Math.round(disk * 100) / 100,
      models: imgList.map(m => m.id),
    };
  }
  return out;
}

function modelOptionLabel(choice, isImage) {
  const parts = [];
  if (isImage && choice.comment) {
    const short = choice.comment.length > 42 ? choice.comment.slice(0, 42) + "..." : choice.comment;
    parts.push(short);
  }
  if ((choice.vram_gb || 0) > 0) parts.push((choice.vram_gb || 0).toFixed(1) + " GB VRAM");
  if ((choice.disk_gb || 0) > 0) parts.push((choice.disk_gb || 0).toFixed(1) + " GB HDD");
  return parts.length ? (choice.id + " (" + parts.join(" · ") + ")") : choice.id;
}

function renderModelSelect(slot, label, currentVal, disabled, isImage) {
  const list = modelChoices[slot] || [];
  if (!list.length) return "";
  const opts = list.map(m =>
    '<option value="' + escapeHtml(m.id) + '"' + (m.id === currentVal ? " selected" : "") + '>' + escapeHtml(modelOptionLabel(m, isImage)) + '</option>'
  ).join("");
  return (
    '<label class="model-field">' + escapeHtml(label) +
      '<select class="model-select" id="model_' + escapeHtml(slot) + '" data-model-slot="' + escapeHtml(slot) + '"' + (disabled ? " disabled" : "") + '>' + opts + '</select>' +
    '</label>'
  );
}

function renderServiceModels(roleId, checked, models) {
  if (roleId === "llama") {
    return '<div class="service-models">' + renderModelSelect("llama", "Model", models.llama || "", !checked, false) + renderServiceAdvancedToggle(roleId) + '</div>';
  }
  if (roleId === "instruct_llama") {
    return '<div class="service-models">' + renderModelSelect("instruct_llama", "Model", models.instruct_llama || "", !checked, false) + renderServiceAdvancedToggle(roleId) + '</div>';
  }
  if (roleId === "tts") {
    return '<div class="service-models">' + renderModelSelect("tts", "Model", models.tts || "", !checked, false) + '</div>';
  }
  if (roleId === "image_gen") {
    return (
      '<div class="service-models">' +
        renderModelSelect("image_sfw", "SFW", models.image_sfw || "", !checked, true) +
        renderModelSelect("image_nsfw", "NSFW", models.image_nsfw || "", !checked, true) +
      '</div>'
    );
  }
  if (roleId === "stt") {
    return '<div class="service-models">' + renderServiceAdvancedToggle(roleId) + '</div>';
  }
  return "";
}

function roleResourceHint(role, estimates) {
  const map = estimates || effectiveRoleEstimates();
  const e = map[role];
  if (!e) return "";
  const parts = [];
  if ((e.vram_gb || 0) > 0) parts.push((e.vram_gb || 0).toFixed(1) + " GB VRAM");
  if ((e.disk_gb || 0) > 0) parts.push((e.disk_gb || 0).toFixed(1) + " GB HDD");
  return parts.join(" \u00b7 ");
}

function updateSetupResourceHints() {
  const estimates = effectiveRoleEstimates();
  document.querySelectorAll("#setupFeatures .tree-child").forEach(row => {
    const rid = row.getAttribute("data-role");
    const hint = row.querySelector(".resource-hint");
    if (hint) hint.textContent = roleResourceHint(rid, estimates);
  });
}

function readSetupState() {
  const state = {};
  document.querySelectorAll("#setupFeatures .tree-child").forEach(row => {
    const nodeSel = row.querySelector("select.node-select");
    state[row.getAttribute("data-role")] = {
      checked: row.querySelector('input[type="checkbox"]').checked,
      node: nodeSel ? nodeSel.value : "",
    };
  });
  return state;
}

function isBranchExpanded(f, anyChecked) {
  if (Object.prototype.hasOwnProperty.call(setupExpanded, f.id)) return setupExpanded[f.id];
  return f.id === "chat" || anyChecked;
}

function renderNomadSetup(nomad) {
  nomadSettings = nomad || {};
  const box = document.getElementById("setupNomad");
  if (!box) return;
  const activeEl = document.activeElement;
  if (nomadDirty && activeEl && activeEl.closest("#setupNomad")) return;
  if (nomadDirty) { updateNomadFields(); return; }
  const n = nomadSettings;
  document.getElementById("nomadEnabled").checked = !!n.enabled;
  document.getElementById("nomadUrl").value = n.url || "";
  const port = document.getElementById("nomadMeiliPort");
  port.value = (n.meilisearch_port && n.meilisearch_port !== 8600) ? n.meilisearch_port : "";
  updateNomadFields();
}

function updateNomadFields() {
  const enabled = document.getElementById("nomadEnabled").checked;
  document.getElementById("nomadFields").classList.toggle("hidden", !enabled);
  const out = document.getElementById("nomadResolved");
  if (!enabled) { out.textContent = ""; return; }
  const typed = (document.getElementById("nomadUrl").value || "").trim();
  out.textContent = typed ? "" : "Enter the address of the Project NOMAD server, e.g. 192.168.2.158.";
}

function readNomadSetup() {
  return {
    enabled: document.getElementById("nomadEnabled").checked,
    url: (document.getElementById("nomadUrl").value || "").trim(),
    meilisearch_port: (document.getElementById("nomadMeiliPort").value || "").trim(),
  };
}


const SERVICE_ADVANCED = {
  llama: { title: "Primary LLM Advanced", port: "llama_server_port", portLabel: "LLM server port", portDefault: 8080, tuning: true, slot: "llama" },
  instruct_llama: { title: "Instruct Model Advanced", port: "instruct_server_port", portLabel: "Instruct server port", portDefault: 8081, tuning: true, slot: "instruct_llama" },
  stt: { title: "Speech-to-Text Advanced", port: "stt_workers", portLabel: "STT workers", portDefault: 4, tuning: false },
};
const TUNING_KEYS = ["max_context", "gpu_layers", "flash_attn", "temp", "n_parallel", "extra_args"];

function serviceTuningDefaults(service) {
  const spec = SERVICE_ADVANCED[service];
  const fallback = service === "instruct_llama"
    ? { max_context: 16384, gpu_layers: -1, flash_attn: "on", temp: 0.0, n_parallel: 2, extra_args: "--cache-type-k q8_0 --cache-type-v q8_0" }
    : { max_context: 4096, gpu_layers: -1, flash_attn: "on", temp: 0.7, n_parallel: 2, extra_args: "" };
  const chosen = readSelectedModels()[spec.slot];
  const reg = (findModelChoice(spec.slot, chosen) || {}).llama || {};
  const out = {};
  TUNING_KEYS.forEach(k => { out[k] = (reg[k] !== undefined && reg[k] !== null && reg[k] !== "") ? reg[k] : fallback[k]; });
  return out;
}

function renderServiceAdvancedToggle(service) {
  if (!SERVICE_ADVANCED[service]) return "";
  const open = !!serviceAdvOpen[service];
  return '<button type="button" class="secondary service-adv-toggle" data-service-adv="' + escapeHtml(service) + '" aria-expanded="' + (open ? "true" : "false") + '">Advanced ' + (open ? "\u25be" : "\u25b8") + '</button>';
}

function serviceAdvancedDefaults(service) {
  const spec = SERVICE_ADVANCED[service];
  const out = {};
  out[spec.port] = spec.portDefault;
  if (spec.tuning) Object.assign(out, serviceTuningDefaults(service));
  return out;
}

function sameSettingValue(a, b) {
  const sa = String(a ?? "").trim();
  const sb = String(b ?? "").trim();
  if (sa === sb) return true;
  if (sa !== "" && sb !== "" && !isNaN(sa) && !isNaN(sb)) return Number(sa) === Number(sb);
  return false;
}

// Defaults currently shown in each panel (for the model selected when it was rendered or last changed).
const serviceAdvShownDefaults = {};

function renderServiceAdvancedPanel(service) {
  const spec = SERVICE_ADVANCED[service];
  if (!spec) return "";
  const saved = serviceSettings[service] || {};
  const open = !!serviceAdvOpen[service];
  const d = serviceAdvancedDefaults(service);
  serviceAdvShownDefaults[service] = d;
  const shown = key => {
    const v = saved[key];
    return (v === undefined || v === null || String(v).trim() === "") ? d[key] : v;
  };
  let fields = '<label class="field">' + spec.portLabel + '<input data-ss="' + service + '.' + spec.port + '" type="number" min="1"' + (spec.tuning ? ' max="65535"' : '') + ' value="' + escapeHtml(shown(spec.port)) + '"></label>';
  if (spec.tuning) {
    const flash = String(shown("flash_attn"));
    const flashOpts = ["on", "off", "auto"];
    if (!flashOpts.includes(flash)) flashOpts.unshift(flash);
    fields +=
      '<label class="field">max_context<input data-ss="' + service + '.max_context" data-tuning="max_context" type="number" min="512" value="' + escapeHtml(shown("max_context")) + '"></label>' +
      '<label class="field">gpu_layers<input data-ss="' + service + '.gpu_layers" data-tuning="gpu_layers" type="number" value="' + escapeHtml(shown("gpu_layers")) + '"></label>' +
      '<label class="field">flash_attn<select data-ss="' + service + '.flash_attn" data-tuning="flash_attn">' +
        flashOpts.map(o => '<option value="' + escapeHtml(o) + '"' + (flash === o ? " selected" : "") + '>' + escapeHtml(o) + '</option>').join("") +
      '</select></label>' +
      '<label class="field">temp<input data-ss="' + service + '.temp" data-tuning="temp" type="number" step="0.05" value="' + escapeHtml(shown("temp")) + '"></label>' +
      '<label class="field">n_parallel<input data-ss="' + service + '.n_parallel" data-tuning="n_parallel" type="number" min="1" value="' + escapeHtml(shown("n_parallel")) + '"></label>' +
      '<label class="field field-wide">extra_args<input data-ss="' + service + '.extra_args" data-tuning="extra_args" value="' + escapeHtml(shown("extra_args")) + '"></label>';
  }
  return (
    '<div class="service-adv' + (open ? "" : " hidden") + '" data-service-adv-panel="' + escapeHtml(service) + '">' +
      '<div class="node-adv-title">' + spec.title + '</div>' +
      '<div class="adv-grid">' + fields + '</div>' +
      '<div class="row" style="margin-top:.6rem">' +
        '<button type="button" class="secondary service-adv-reset" data-service-adv-reset="' + escapeHtml(service) + '">Reset to defaults</button>' +
      '</div>' +
    '</div>'
  );
}

function readServiceAdvanced() {
  // Only values that differ from the current defaults are sent, so untouched defaults stay "default"
  // (and follow the model's registry.json defaults) and reset fields clear a saved override.
  const out = {};
  document.querySelectorAll("#setupFeatures [data-ss]").forEach(el => {
    const [service, key] = el.getAttribute("data-ss").split(".");
    if (!out[service]) out[service] = {};
    const val = (el.value || "").trim();
    if (!val) return;
    const d = serviceAdvancedDefaults(service);
    if (key in d && sameSettingValue(val, d[key])) return;
    out[service][key] = val;
  });
  return out;
}

function renderServiceAdvanced(saved) {
  if (!serviceAdvDirty) serviceSettings = saved || {};
}

function resetServiceAdvanced(service) {
  const panel = document.querySelector('#setupFeatures [data-service-adv-panel="' + CSS.escape(service) + '"]');
  if (!panel) return;
  const d = serviceAdvancedDefaults(service);
  panel.querySelectorAll("[data-ss]").forEach(el => {
    const key = el.getAttribute("data-ss").split(".")[1];
    if (key in d) el.value = d[key];
  });
  serviceAdvShownDefaults[service] = d;
  serviceAdvDirty = true;
  saveSetupModelsAndServices("services");
}

function updateServiceTuningDefaults(service) {
  const panel = document.querySelector('#setupFeatures [data-service-adv-panel="' + service + '"]');
  if (!panel) return;
  const prev = serviceAdvShownDefaults[service] || {};
  const d = serviceAdvancedDefaults(service);
  // Fields still at the previous model's default (or empty) follow the new model; edits are kept.
  panel.querySelectorAll("[data-tuning]").forEach(el => {
    const key = el.getAttribute("data-tuning");
    const cur = (el.value || "").trim();
    if (cur === "" || sameSettingValue(cur, prev[key])) el.value = d[key];
  });
  serviceAdvShownDefaults[service] = d;
}

function renderSetup(features, nodes, activeRoles) {
  setupFeatures = features || [];
  activeRoleAssignments = activeRoles || {};
  const el = document.getElementById("setupFeatures");
  if (!setupFeatures.length) {
    el.innerHTML = '<p class="muted">No features available.</p>';
    return;
  }
  const activeEl = document.activeElement;
  if (activeEl && activeEl.closest("#setupSection") && (activeEl.tagName === "SELECT" || activeEl.tagName === "INPUT")) {
    return;
  }
  const draftServices = serviceAdvDirty ? readServiceAdvanced() : null;
  if (draftServices) serviceSettings = draftServices;
  const draft = setupDirty ? readSetupState() : null;
  const draftModels = setupDirty ? readSelectedModels() : selectedModels;
  const estimates = effectiveRoleEstimates();
  el.innerHTML = '<div class="setup-tree">' + setupFeatures.map(f => {
    const fid = escapeHtml(f.id);
    const services = featureServices(f);
    const children = services.map(sv => {
      const rid = escapeHtml(sv.id);
      let checked, target;
      if (draft && draft[sv.id]) {
        checked = draft[sv.id].checked;
        target = draft[sv.id].node;
      } else {
        checked = Object.prototype.hasOwnProperty.call(activeRoleAssignments, sv.id);
        target = activeRoleAssignments[sv.id] || "";
      }
      if (target && !nodes.some(n => n.node_id === target)) target = "";
      const opts = '<option value="">Select node...</option>' + nodes.map(n =>
        '<option value="' + escapeHtml(n.node_id) + '"' + (n.node_id === target ? " selected" : "") + '>' + escapeHtml(nodeOptionLabel(n)) + '</option>'
      ).join("");
      return (
        '<div class="tree-item">' +
        '<div class="tree-child" data-role="' + rid + '" data-feature="' + fid + '">' +
          '<input type="checkbox" id="svc_' + rid + '" data-role="' + rid + '" ' + (checked ? "checked" : "") + '>' +
          '<label class="service-name" for="svc_' + rid + '"><span class="role-dot" style="background:' + roleColor(sv.id) + '"></span>' + escapeHtml(sv.label) + '</label>' +
          '<span class="service-desc" title="' + escapeHtml(serviceDescription(sv)) + '">' + escapeHtml(serviceDescription(sv)) + '</span>' +
          '<span class="resource-hint">' + escapeHtml(roleResourceHint(sv.id, estimates)) + '</span>' +
          '<select class="node-select" id="svcnode_' + rid + '" data-role="' + rid + '" ' + (checked ? "" : "disabled") + '>' + opts + '</select>' +
          renderServiceModels(sv.id, checked, draftModels) +
        '</div>' +
        renderServiceAdvancedPanel(sv.id) +
        '</div>'
      );
    }).join("");
    const anyActive = services.some(sv => (draft && draft[sv.id]) ? draft[sv.id].checked : Object.prototype.hasOwnProperty.call(activeRoleAssignments, sv.id));
    const expanded = isBranchExpanded(f, anyActive);
    return (
      '<div class="tree-branch" data-feature="' + fid + '">' +
        '<div class="tree-parent">' +
          '<button type="button" class="tree-toggle" data-feature="' + fid + '" aria-expanded="' + (expanded ? "true" : "false") + '" title="Expand / collapse">' + (expanded ? "\u25be" : "\u25b8") + '</button>' +
          '<input type="checkbox" class="feature-check" id="feat_' + fid + '" data-feature="' + fid + '">' +
          '<span class="tree-title">' +
            '<label class="feature-name" for="feat_' + fid + '">' + escapeHtml(f.label) + '</label>' +
            '<span class="role-desc">' + escapeHtml(f.description) + '</span>' +
          '</span>' +
          '<span class="tree-summary" id="featsum_' + fid + '"></span>' +
        '</div>' +
        '<div class="tree-children' + (expanded ? "" : " collapsed") + '" data-feature="' + fid + '">' + children + '</div>' +
      '</div>'
    );
  }).join("") + '</div>';
  refreshSetupTree();
}

function refreshSetupTree() {
  const state = readSetupState();
  setupFeatures.forEach(f => {
    const services = featureServices(f);
    const parent = document.getElementById("feat_" + f.id);
    if (!parent) return;
    const checkedServices = services.filter(sv => state[sv.id] && state[sv.id].checked);
    parent.checked = services.length > 0 && checkedServices.length === services.length;
    parent.indeterminate = checkedServices.length > 0 && checkedServices.length < services.length;
    const summary = document.getElementById("featsum_" + f.id);
    if (!summary) return;
    if (!checkedServices.length) {
      summary.textContent = "";
      return;
    }
    const targets = Array.from(new Set(checkedServices.map(sv => state[sv.id].node).filter(Boolean)));
    const missing = checkedServices.some(sv => !state[sv.id].node);
    let text;
    if (!targets.length) text = "No node chosen";
    else if (targets.length === 1) text = nodeName(targets[0]) + (missing ? " (+ unassigned)" : "");
    else text = "Split across " + targets.length + " nodes";
    if (checkedServices.length < services.length) text = checkedServices.length + "/" + services.length + " services \u00b7 " + text;
    summary.textContent = text;
  });
  updateHfTokenNotice();
}

function plannedRoleAssignments() {
  const assignments = {};
  Object.entries(readSetupState()).forEach(([rid, st]) => {
    if (st.checked) assignments[rid] = st.node;
  });
  return assignments;
}

function plannedRolesByNode() {
  const roles = {};
  currentNodes.forEach(n => {
    roles[n.node_id] = new Set((n.mode === "hub" || (n.roles || []).includes("hub")) ? ["hub"] : []);
  });
  Object.entries(plannedRoleAssignments()).forEach(([role, target]) => {
    if (target && roles[target]) roles[target].add(role);
  });
  const out = {};
  Object.keys(roles).forEach(nid => { out[nid] = VALID_ROLE_ORDER.filter(r => roles[nid].has(r)); });
  return out;
}

function effectiveRoles(n, planned) {
  if (setupDirty && planned && planned[n.node_id]) return planned[n.node_id];
  return n.roles || [];
}

function estimateUsage(n, roles) {
  const estimates = effectiveRoleEstimates();
  let ram = 0, vram = 0, disk = 0;
  Array.from(new Set(roles)).forEach(r => {
    const e = estimates[r];
    if (!e) return;
    ram += e.ram_gb || 0;
    vram += e.vram_gb || 0;
    disk += e.disk_gb || 0;
  });
  const ramTotal = nodeRamGb(n), vramTotal = nodeVramGb(n), diskFree = nodeDiskFreeGb(n);
  const issues = [];
  if (ramTotal > 0 && ram > ramTotal) issues.push("RAM");
  if (vram > 0 && vram > vramTotal) issues.push("VRAM");
  if (diskFree > 0 && disk > diskFree) issues.push("HDD");
  return { ram: ram, ramTotal: ramTotal, vram: vram, vramTotal: vramTotal, disk: disk, diskFree: diskFree, issues: issues };
}

function usageRow(label, used, total, isVram, roles, key) {
  const over = (total > 0 && used > total) || (total === 0 && used > 0);
  const denom = over ? used : (total > 0 ? total : 1);
  const estimates = effectiveRoleEstimates();
  const segs = Array.from(new Set(roles)).map(r => {
    const val = (estimates[r] && estimates[r][key]) || 0;
    if (val <= 0) return "";
    const pct = Math.min(100, (val / denom) * 100);
    const tip = escapeHtml(r + ": " + val.toFixed(1) + " GB " + label);
    return '<div class="usage-seg" style="width:' + pct.toFixed(2) + '%;background:' + roleColor(r) + '" title="' + tip + '"></div>';
  }).join("");
  const totalText = total > 0 ? total.toFixed(1) + " GB" : (isVram ? "no GPU" : "?");
  return (
    '<div class="usage-row">' +
      '<span class="usage-label">' + label + '</span>' +
      '<div class="usage-track' + (over ? ' over' : '') + '">' + segs + '</div>' +
      '<span class="usage-value' + (over ? ' over' : '') + '">' + used.toFixed(1) + ' / ' + totalText + '</span>' +
    '</div>'
  );
}

function renderUsage(n, roles, pending) {
  const u = estimateUsage(n, roles);
  const fits = u.issues.length === 0;
  return (
    '<div class="usage">' +
      usageRow("RAM", u.ram, u.ramTotal, false, roles, "ram_gb") +
      usageRow("VRAM", u.vram, u.vramTotal, true, roles, "vram_gb") +
      usageRow("HDD", u.disk, u.diskFree, false, roles, "disk_gb") +
      '<div class="usage-foot">' +
        (fits ? '<span class="pill ok">Fits</span>' : '<span class="pill err">Over capacity (' + escapeHtml(u.issues.join(", ")) + ')</span>') +
        (pending ? '<span class="pill pending">pending changes</span>' : '') +
        '<span class="muted">' + (estimatesSource === "registry.json" ? "estimated from registry.json" : "estimated (placeholder)") + '</span>' +
      '</div>' +
    '</div>'
  );
}

function renderRolePills(roles) {
  if (!roles.length) return '<span class="muted" style="font-size:.85rem">No services assigned</span>';
  return roles.map(r => '<span class="pill"><span class="role-dot" style="background:' + roleColor(r) + '"></span>' + escapeHtml(r) + '</span>').join("");
}

function refreshNodeSummaries() {
  const planned = setupDirty ? plannedRolesByNode() : null;
  currentNodes.forEach(n => {
    const sel = CSS.escape(n.node_id);
    const card = document.querySelector('#nodesList .node-card[data-node="' + sel + '"]');
    if (!card) return;
    const roles = effectiveRoles(n, planned);
    const pending = setupDirty;
    card.querySelector(".role-pills").innerHTML = renderRolePills(roles);
    card.querySelector('[id^="usage_"]').innerHTML = renderUsage(n, roles, pending);
  });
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

function revisionText(rev) {
  const text = String(rev || "").trim();
  if (!text) return "-";
  return /^rev[-_ ]/i.test(text) ? text : ("rev " + text);
}

function runtimeBadge(n) {
  const state = n.runtime_state || "";
  if (!state) return "";
  const labels = { stopped: "Stopped", initialising: "Initialising", ready: "Ready" };
  const classes = { stopped: "pill err", initialising: "pill warn", ready: "pill ok" };
  return ' <span class="' + (classes[state] || "pill") + '">' + escapeHtml(labels[state] || state) + '</span>';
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

function renderDeployStrip(n) {
  const status = n.deploy_status || (n.synced ? "Synced" : "Pending");
  const synced = status === "Synced";
  const d = n.deploy || {};
  const nid = escapeHtml(n.node_id);
  const failed = status === "Failed";
  const canceled = status === "Canceled";
  const canceling = status === "Canceling\u2026";
  const canCancel = !failed && !canceled && !canceling;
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
        (target ? '<span class="muted">' + escapeHtml(target) + '</span>' : '') +
        (started ? '<span class="muted deploy-elapsed" data-started="' + escapeHtml(started) + '"></span>' : '') +
        (message ? '<span class="muted">' + ((target || started) ? '&middot; ' : '') + escapeHtml(message) + '</span>' : '') +
        (canCancel ? '<button type="button" class="secondary deploy-cancel-btn" data-cancel-node="' + nid + '">Cancel</button>' : '') +
      '</div>' +
      deployBarHtml(d, failed || canceled) +
      logHtml +
    '</div>'
  );
}

function renderNodes(nodes, validBackends) {
  const el = document.getElementById("nodesList");
  if (!nodes.length) {
    el.innerHTML = '<p class="muted">No paired nodes yet. Probe a host or wait for LAN discovery above.</p>';
    return;
  }
  const active = document.activeElement;
  if (active && active.closest("#nodesList") && (active.tagName === "INPUT" || active.tagName === "SELECT")) {
    return;
  }
  if (hasSelectionInside(el)) return;
  const openAdvanced = new Set(
    Array.from(el.querySelectorAll("details[data-node]")).filter(d => d.open).map(d => d.getAttribute("data-node"))
  );
  const deployLogScroll = {};
  el.querySelectorAll("pre.deploy-log").forEach(pre => {
    deployLogScroll[pre.getAttribute("data-deploy-log-pre")] = pre.scrollTop;
  });
  const openCompose = {};
  el.querySelectorAll("pre.compose").forEach(pre => {
    if (!pre.classList.contains("hidden")) openCompose[pre.id] = pre.textContent;
  });
  const savedDrafts = {};
  const savedMsgs = {};
  el.querySelectorAll('.node-card[data-node] span.msg[id^="msg_"]').forEach(span => {
    if (span.textContent) savedMsgs[span.id.slice(4)] = { text: span.textContent, kind: span.classList.contains("err") ? "err" : (span.classList.contains("ok") ? "ok" : "") };
  });
  dirtyNodes.forEach(nid => {
    const card = el.querySelector('.node-card[data-node="' + CSS.escape(nid) + '"]');
    if (!card) return;
    savedDrafts[nid] = {
      gpu: card.querySelector('select[id^="gpu_"]')?.value,
      src: card.querySelector('input[id^="src_"]')?.value,
      settings: readNodeAdvancedFromCard(card),
    };
  });
  el.innerHTML = nodes.map(n => {
    const nid = escapeHtml(n.node_id);
    const draft = savedDrafts[n.node_id];
    const effectiveGpu = (draft && draft.gpu !== undefined) ? draft.gpu : n.gpu_backend;
    const effectiveSrc = (draft && draft.src !== undefined) ? draft.src : (n.source_url || "");
    const ns = (draft && draft.settings) ? draft.settings : (n.settings || {});
    const dotClass = n.online ? "dot-ok" : "dot-offline";
    const statusText = n.online ? "Online" : "Offline";
    const deployStatus = n.deploy_status || (n.synced ? "Synced" : "Pending");
    const syncText = deployStatus === "Pending" ? ("Pending " + (n.desired_revision || "")) : deployStatus;
    const backendOpts = validBackends.map(b =>
      '<option value="' + escapeHtml(b) + '" ' + (effectiveGpu === b ? "selected" : "") + '>' + escapeHtml(b) + '</option>'
    ).join("");
    return (
      '<div class="node-card" data-node="' + nid + '">' +
        '<div class="node-head">' +
          '<div>' +
            '<span class="status-dot ' + dotClass + '"></span>' +
            '<strong>' + escapeHtml(n.hostname || n.node_id) + '</strong>' +
            (n.ip ? ' <span class="muted">&middot; ' + escapeHtml(n.ip) + '</span>' : '') +
            ' <span class="muted">(' + escapeHtml(n.mode) + (n.agent_version ? " · v" + escapeHtml(n.agent_version) : "") + ')</span>' +
          '</div>' +
          '<div class="node-head-actions" style="display:flex;align-items:center;gap:.75rem;flex-wrap:wrap">' +
            '<span class="' + (n.online ? 'txt-ok' : 'txt-err') + '">' + statusText + '</span><span class="muted"> &middot; ' + escapeHtml(syncText) + ' &middot; ' + escapeHtml(revisionText(n.applied_revision)) + '</span>' + runtimeBadge(n) +
            '<button type="button" class="secondary" style="padding:.2rem .55rem;font-size:.8rem" data-update-node="' + nid + '">Update agent</button>' +
            '<button type="button" class="danger" style="padding:.2rem .55rem;font-size:.8rem" data-remove-node="' + nid + '">Remove node</button>' +
          '</div>' +
        '</div>' +
        '<div class="meta-line">' +
          escapeHtml(fmtHardware(n.hardware)) + '<br>' +
          escapeHtml(fmtContainers(n.containers)) +
          ((ns.host_models_dir || (n.roles || []).some(r => r !== "hub"))
            ? '<br>Models dir: <code>' + escapeHtml(ns.host_models_dir || "/var/lib/Rueckgrat/models") + '</code>' +
              (ns.host_models_dir ? ' <span class="muted">(custom)</span>' : '')
            : '') +
          (n.last_error ? '<br><span style="color:var(--err)">Last error: ' + escapeHtml(n.last_error) + '</span>' : '') +
        '</div>' +
        renderDeployStrip(n) +
        '<div class="role-pills" id="pills_' + nid + '"></div>' +
        '<div id="usage_' + nid + '"></div>' +
        '<details data-node="' + nid + '"' + (openAdvanced.has(nid) ? " open" : "") + '>' +
          '<summary>Advanced</summary>' +
          '<div class="row" style="margin-top:.6rem">' +
            '<label class="muted">GPU type <select id="gpu_' + nid + '">' + backendOpts + '</select></label>' +
            '<input id="src_' + nid + '" style="flex:1;min-width:200px" value="' + escapeHtml(effectiveSrc) + '" placeholder="Source override (blank = cluster default)">' +
            '<span id="msg_' + nid + '" class="msg" style="margin:0"></span>' +
          '</div>' +
          '<div class="node-adv-section">' +
            '<div class="node-adv-title">Node Runtime &amp; Paths</div>' +
            '<div class="adv-grid">' +
              '<label class="field field-wide">Models directory on disk (HOST_MODELS_DIR)<input data-ns="host_models_dir" value="' + escapeHtml(ns.host_models_dir || "/var/lib/Rueckgrat/models") + '" title="Absolute path on this node (no ..)"></label>' +
              '<label class="field">Node port<input data-ns="node_port" type="number" min="1" max="65535" value="' + escapeHtml(ns.node_port ?? 8001) + '"></label>' +
            '</div>' +
          '</div>' +
          '<div class="row node-compose-row" style="margin-top:.75rem">' +
            '<button type="button" class="secondary" data-compose-node="' + nid + '">Preview Compose</button>' +
            '<button type="button" class="secondary copy-log-btn" data-copy-log="compose_' + nid + '">Copy</button>' +
          '</div>' +
          '<pre id="compose_' + nid + '" class="compose hidden"></pre>' +
        '</details>' +
      '</div>'
    );
  }).join("");
  refreshNodeSummaries();
  updateDeployElapsed();
  el.querySelectorAll("pre.deploy-log").forEach(pre => {
    const key = pre.getAttribute("data-deploy-log-pre");
    pre.scrollTop = (key in deployLogScroll) ? deployLogScroll[key] : pre.scrollHeight;
  });
  Object.keys(openCompose).forEach(id => {
    const pre = document.getElementById(id);
    if (pre) {
      pre.textContent = openCompose[id];
      pre.classList.remove("hidden");
    }
  });
  Object.entries(savedMsgs).forEach(([nid, m]) => {
    const span = document.getElementById("msg_" + nid);
    if (span) {
      span.className = "msg" + (m.kind ? " " + m.kind : "");
      span.textContent = m.text;
    }
  });
}

const NODE_SETTING_DEFAULTS = { host_models_dir: "/var/lib/Rueckgrat/models", node_port: 8001 };

function readNodeAdvancedFromCard(card) {
  const settings = { llama: {}, instruct_llama: {} };
  if (!card) return settings;
  card.querySelectorAll("[data-ns]").forEach(el => {
    const path = el.getAttribute("data-ns");
    const val = (el.value || "").trim();
    if (!val) return;
    // a value equal to the default stays "default" (not stored as a custom override)
    if (path in NODE_SETTING_DEFAULTS && sameSettingValue(val, NODE_SETTING_DEFAULTS[path])) return;
    if (path.includes(".")) {
      const [grp, key] = path.split(".");
      settings[grp][key] = val;
    } else {
      settings[path] = val;
    }
  });
  return settings;
}

async function loadState() {
  try {
    const url = existingSearchActive ? "/api/cluster/nodes?include_existing=true" : "/api/cluster/nodes";
    const data = await apiFetch(url);
    showApp();
    renderSettings(data.settings || {});
    renderPeers(data.discovered_peers || []);
    if (existingSearchActive) renderExistingPeers(data.existing_peers || []);
    currentNodes = data.nodes || [];
    renderCloudflareNodeOptions(currentNodes);
    renderLocalSourceNodeOptions(currentNodes);
    updateLocalSourceBadge();
    roleEstimates = data.role_estimates || {};
    modelChoices = data.model_choices || {};
    selectedModels = data.models || (data.settings && data.settings.models) || {};
    sdxlConfigDiskGb = data.sdxl_config_disk_gb || 0;
    estimatesArePlaceholder = data.estimates_are_placeholder !== false;
    estimatesSource = data.estimates_source || (estimatesArePlaceholder ? "placeholder" : "registry.json");
    renderSetup(data.features || [], currentNodes, data.active_role_assignments || data.active_feature_assignments || {});
    renderNomadSetup((data.settings || {}).nomad || {});
    renderServiceAdvanced((data.settings || {}).service_settings || {});
    renderNodes(currentNodes, data.valid_gpu_backends || []);
  } catch (err) {
    if (err.message !== "Unauthorized") {
      document.getElementById("nodesList").innerHTML = '<p class="msg err">' + escapeHtml(err.message) + '</p>';
    }
  }
}

async function pairHost(agentUrl, inputId) {
  const code = inputId ? (document.getElementById(inputId)?.value || "").trim() : "";
  const isReconnect = !inputId;
  const msg = document.getElementById("pairMsg");
  msg.className = "msg";
  msg.textContent = (isReconnect ? "Reconnecting " : "Pairing ") + agentUrl + "...";
  try {
    const hubUrl = window.location.origin;
    await apiFetch("/api/cluster/nodes/pair", {
      method: "POST",
      body: JSON.stringify({ agent_url: agentUrl, pairing_code: code, hub_url: hubUrl }),
    });
    document.getElementById("probeResult").innerHTML = "";
    msg.className = "msg ok";
    msg.textContent = (isReconnect ? "Reconnected " : "Paired ") + agentUrl + ".";
    await loadState();
  } catch (err) {
    msg.className = "msg err";
    msg.textContent = err.message;
  }
}

async function searchExistingNodes() {
  existingSearchActive = true;
  const msg = document.getElementById("pairMsg");
  msg.className = "msg";
  msg.textContent = "Searching for existing nodes on the LAN...";
  try {
    const data = await apiFetch("/api/cluster/nodes?include_existing=true");
    renderPeers(data.discovered_peers || []);
    renderExistingPeers(data.existing_peers || []);
    msg.textContent = "";
  } catch (err) {
    msg.className = "msg err";
    msg.textContent = err.message;
  }
}

// inline save feedback per node, kept across the re-render that follows a save
const nodeSavesInFlight = new Map();

function setNodeSaveMsg(nodeId, text, kind) {
  const msg = document.getElementById("msg_" + nodeId);
  if (!msg) return;
  msg.className = "msg" + (kind ? " " + kind : "");
  msg.textContent = text || "";
}

function nodeOverridesUnchanged(node, gpu, src, settings) {
  if (!node) return false;
  if ((node.gpu_backend || "") !== gpu) return false;
  if ((node.source_url || "").trim() !== src) return false;
  const saved = node.settings || {};
  for (const key of ["host_models_dir", "node_port"]) {
    const a = settings[key] ?? "";
    let b = saved[key] ?? "";
    // a stored default counts as "default", like the form sends it
    if (key in NODE_SETTING_DEFAULTS && b !== "" && sameSettingValue(b, NODE_SETTING_DEFAULTS[key])) b = "";
    if (!sameSettingValue(a, b)) return false;
  }
  return true;
}

function saveNodeOverrides(nodeId) {
  // one save per node at a time; a change during a save runs once more afterwards
  const running = nodeSavesInFlight.get(nodeId);
  if (running) return running.then(() => saveNodeOverrides(nodeId));
  const job = doSaveNodeOverrides(nodeId).finally(() => nodeSavesInFlight.delete(nodeId));
  nodeSavesInFlight.set(nodeId, job);
  return job;
}

async function doSaveNodeOverrides(nodeId) {
  const node = currentNodes.find(n => n.node_id === nodeId);
  const gpuEl = document.getElementById("gpu_" + nodeId);
  const srcEl = document.getElementById("src_" + nodeId);
  const card = document.querySelector('#nodesList .node-card[data-node="' + CSS.escape(nodeId) + '"]');
  if (!gpuEl || !srcEl || !card) return true;
  const roles = node ? (node.roles || []) : [];
  const gpu = gpuEl.value;
  const src = srcEl.value.trim();
  const nodeSettings = readNodeAdvancedFromCard(card);
  if (nodeOverridesUnchanged(node, gpu, src, nodeSettings)) {
    dirtyNodes.delete(nodeId);
    return true;
  }
  setNodeSaveMsg(nodeId, "Saving\u2026", "");
  try {
    const updated = await apiFetch("/api/cluster/nodes/" + encodeURIComponent(nodeId) + "/roles", {
      method: "PUT",
      body: JSON.stringify({ roles: roles, gpu_backend: gpu, source_url: src, settings: nodeSettings }),
    });
    dirtyNodes.delete(nodeId);
    if (node) Object.assign(node, updated);
    setNodeSaveMsg(nodeId, "Saved \u2014 deploying " + (updated.desired_revision || "next revision"), "ok");
    await loadState();
    return true;
  } catch (err) {
    if (err.message === "Unauthorized") return false;
    setNodeSaveMsg(nodeId, err.message, "err");
    return false;
  }
}

async function flushNodeOverrides() {
  let ok = true;
  for (const nid of Array.from(dirtyNodes)) {
    if (!(await saveNodeOverrides(nid))) ok = false;
  }
  return ok;
}

async function toggleCompose(nodeId) {
  const pre = document.getElementById("compose_" + nodeId);
  if (!pre.classList.contains("hidden")) {
    pre.classList.add("hidden");
    return;
  }
  pre.textContent = "Loading...";
  pre.classList.remove("hidden");
  try {
    const data = await apiFetch("/api/cluster/nodes/" + encodeURIComponent(nodeId) + "/compose");
    pre.textContent = "# revision: " + data.revision + "\n# source: " + data.source_url + "\n\n" + data.compose_yml + "\n# .env\n" + data.env_file;
  } catch (err) {
    pre.textContent = "Error: " + err.message;
  }
}

async function cancelNodeDeploy(nodeId, btn) {
  if (btn) {
    btn.disabled = true;
    btn.textContent = "Canceling\u2026";
  }
  try {
    await apiFetch("/api/cluster/nodes/" + encodeURIComponent(nodeId) + "/cancel", { method: "POST" });
    await loadState();
  } catch (err) {
    if (btn) {
      btn.disabled = false;
      btn.textContent = "Cancel";
    }
    alert("Failed to cancel deploy: " + err.message);
  }
}

async function removeNode(nodeId) {
  if (!confirm("Remove node " + nodeId + " from this cluster?")) return;
  await apiFetch("/api/cluster/nodes/" + encodeURIComponent(nodeId), { method: "DELETE" });
  await loadState();
}

const markNodeDirty = e => {
  const card = e.target.closest(".node-card[data-node]");
  if (card) dirtyNodes.add(card.getAttribute("data-node"));
};
const onNodeEdit = e => { markNodeDirty(e); refreshNodeSummaries(); };
// typing only marks the draft dirty (so the auto-refresh keeps it); saving happens on change (select, blur, Enter)
trackDeployLogToggles("nodesList");
document.getElementById("nodesList").addEventListener("input", onNodeEdit);
function isNodeOverrideField(t) {
  if (!t) return false;
  const id = t.id || "";
  return id.startsWith("gpu_") || id.startsWith("src_") || Boolean(t.hasAttribute && t.hasAttribute("data-ns"));
}
document.getElementById("nodesList").addEventListener("change", e => {
  onNodeEdit(e);
  const card = e.target.closest(".node-card[data-node]");
  if (card && isNodeOverrideField(e.target)) saveNodeOverrides(card.getAttribute("data-node"));
});
document.getElementById("nodesList").addEventListener("keydown", e => {
  if (e.key !== "Enter" || !isNodeOverrideField(e.target) || e.target.tagName !== "INPUT") return;
  const card = e.target.closest(".node-card[data-node]");
  if (!card) return;
  e.preventDefault();
  saveNodeOverrides(card.getAttribute("data-node"));
});

document.getElementById("setupSection").addEventListener("change", e => {
  const t = e.target;
  if (t.classList.contains("tree-toggle")) return;
  if (t.hasAttribute("data-ss")) return;
  setupDirty = true;
  if (t.classList.contains("feature-check")) {
    const branch = t.closest(".tree-branch");
    branch.querySelectorAll('.tree-child input[type="checkbox"]').forEach(cb => {
      cb.checked = t.checked;
      cb.closest(".tree-child").querySelectorAll("select").forEach(sel => { sel.disabled = !t.checked; });
    });
  } else if (t.type === "checkbox") {
    const row = t.closest(".tree-child");
    if (row) row.querySelectorAll("select").forEach(sel => { sel.disabled = !t.checked; });
  }
  const msg = document.getElementById("setupMsg");
  msg.className = "msg";
  msg.textContent = "";
  updateSetupResourceHints();
  refreshSetupTree();
  refreshNodeSummaries();
  if (t.type === "checkbox" || (t.tagName === "SELECT" && t.classList.contains("node-select"))) saveSetupSelection();
});

function saveSetupSelection() {
  return queueAutosave("setupSelection", doSaveSetupSelection);
}

async function doSaveSetupSelection() {
  // auto-save the ticked services and their nodes so they survive leaving and reopening the page; nothing is deployed
  showAutosaveMsg("setupMsg", "Saving\u2026", "");
  try {
    await putDeferredSettings({ setup_role_assignments: plannedRoleAssignments() });
    showAutosaveMsg("setupMsg", "Saved \u2014 click Apply & Deploy to push it to the nodes", "ok");
    return true;
  } catch (err) {
    showAutosaveMsg("setupMsg", err.message, "err");
    return false;
  }
}

document.getElementById("setupSection").addEventListener("click", e => {
  const advBtn = e.target.closest(".service-adv-toggle");
  if (advBtn) {
    const service = advBtn.getAttribute("data-service-adv");
    const open = !serviceAdvOpen[service];
    serviceAdvOpen[service] = open;
    const panel = document.querySelector('#setupFeatures [data-service-adv-panel="' + CSS.escape(service) + '"]');
    if (panel) panel.classList.toggle("hidden", !open);
    advBtn.textContent = "Advanced " + (open ? "\u25be" : "\u25b8");
    advBtn.setAttribute("aria-expanded", open ? "true" : "false");
    return;
  }
  const resetBtn = e.target.closest(".service-adv-reset");
  if (resetBtn) {
    resetServiceAdvanced(resetBtn.getAttribute("data-service-adv-reset"));
    return;
  }
  const btn = e.target.closest(".tree-toggle");
  if (!btn) return;
  const fid = btn.getAttribute("data-feature");
  const children = document.querySelector('#setupFeatures .tree-children[data-feature="' + CSS.escape(fid) + '"]');
  if (!children) return;
  const expand = children.classList.contains("collapsed");
  setupExpanded[fid] = expand;
  children.classList.toggle("collapsed", !expand);
  btn.textContent = expand ? "\u25be" : "\u25b8";
  btn.setAttribute("aria-expanded", expand ? "true" : "false");
});

document.getElementById("setupSuggestBtn").addEventListener("click", async () => {
  const msg = document.getElementById("setupMsg");
  msg.className = "msg";
  msg.textContent = "Suggesting...";
  const state = readSetupState();
  const checked = allServiceIds().filter(rid => state[rid] && state[rid].checked);
  if (!checked.length) {
    msg.className = "msg err";
    msg.textContent = "Check the services you want first.";
    return;
  }
  try {
    const plan = await apiFetch("/api/cluster/plan", {
      method: "POST",
      body: JSON.stringify({ roles: checked, models: readSelectedModels() }),
    });
    Object.entries(plan.role_assignments || {}).forEach(([rid, nid]) => {
      const sel = document.getElementById("svcnode_" + rid);
      if (sel && nid) sel.value = nid;
    });
    setupDirty = true;
    refreshSetupTree();
    refreshNodeSummaries();
    saveSetupSelection();
    msg.className = "msg" + (plan.fits_all === false ? " err" : " ok");
    msg.textContent = plan.fits_all === false
      ? "Suggestion filled in, but at least one node would be over capacity."
      : "Suggestion filled in. Review and click Apply & Deploy.";
  } catch (err) {
    msg.className = "msg err";
    msg.textContent = err.message;
  }
});

document.getElementById("setupApplyBtn").addEventListener("click", async () => {
  const msg = document.getElementById("setupMsg");
  msg.className = "msg";
  const assignments = plannedRoleAssignments();
  const missing = Object.keys(assignments).filter(rid => !assignments[rid]);
  if (missing.length) {
    msg.className = "msg err";
    msg.textContent = "Choose a node for: " + missing.map(serviceLabel).join(", ");
    return;
  }
  msg.textContent = "Applying...";
  const active = document.activeElement;
  if (active && active !== document.body && typeof active.blur === "function") active.blur();
  await flushAutosaves();
  if (!(await flushNodeOverrides())) {
    msg.className = "msg err";
    msg.textContent = "A node override could not be saved. Fix it on the node card first.";
    return;
  }
  try {
    if (settingsDirty && !(await saveAdvancedSettings())) {
      msg.className = "msg err";
      msg.textContent = "Cluster settings could not be saved. Fix them first.";
      return;
    }
    if (cloudflareDirty && !(await saveCloudflareSetup())) {
      msg.className = "msg err";
      msg.textContent = "Cloudflare Tunnel settings could not be saved. Fix them first.";
      return;
    }
    if (nomadDirty && !(await saveNomadSetup())) {
      msg.className = "msg err";
      msg.textContent = "NOMAD settings could not be saved. Fix them first.";
      return;
    }
    const res = await apiFetch("/api/cluster/plan/apply", {
      method: "POST",
      body: JSON.stringify({ role_assignments: assignments, models: readSelectedModels(), nomad: readNomadSetup(), service_settings: readServiceAdvanced() }),
    });
    setupDirty = false;
    nomadDirty = false;
    serviceAdvDirty = false;
    dirtyNodes.clear();
    msg.className = "msg ok";
    const count = (res.updated_nodes || []).length;
    msg.textContent = count ? ("Queued changes for " + count + " node(s) (applies on next heartbeat).") : "No changes needed.";
    await loadState();
  } catch (err) {
    msg.className = "msg err";
    msg.textContent = err.message;
  }
});


let cloudflareDirty = false;
let savedCloudflareNodeId = "";
let savedLocalSourceNodeId = "";
function renderLocalSourceNodeOptions(nodes) {
  const sel = document.getElementById("setLocalSourceNodeId");
  if (!sel) return;
  const list = nodes || [];
  const hub = list.find(isHubNode);
  const previous = settingsDirty ? sel.value : savedLocalSourceNodeId;
  const hubLabel = hub ? ((hub.hostname || hub.ip || "Hub") + " (Hub)") : "Hub";
  const options = ['<option value="">' + escapeHtml(hubLabel) + '</option>'];
  for (const n of list) {
    if (isHubNode(n)) continue;
    const name = n.hostname || n.node_id;
    const label = n.ip && n.ip !== name ? (name + " (" + n.ip + ")") : name;
    options.push('<option value="' + escapeHtml(n.node_id) + '">' + escapeHtml(label) + '</option>');
  }
  sel.innerHTML = options.join("");
  const wanted = previous && !(hub && previous === hub.node_id) ? previous : "";
  sel.value = wanted;
  if (sel.value !== wanted) sel.value = "";
}
function updateLocalSourceBadge() {
  const dirEl = document.getElementById("setLocalSourceDir");
  const nodeEl = document.getElementById("setLocalSourceNodeId");
  const badge = document.getElementById("localSourceBadge");
  const clearBtn = document.getElementById("clearLocalSourceBtn");
  if (!dirEl || !badge) return;
  const dir = (dirEl.value || "").trim();
  if (clearBtn) clearBtn.classList.toggle("hidden", !dir);
  if (!dir) {
    badge.classList.add("hidden");
    badge.textContent = "";
    return;
  }
  const selectedOpt = nodeEl && nodeEl.selectedOptions && nodeEl.selectedOptions[0];
  const nodeLabel = selectedOpt ? selectedOpt.textContent : "Hub";
  badge.textContent = "Local source deploy active: Apply & Deploy will pack " + nodeLabel + ":" + dir + " and deploy it to all nodes instead of the Source URL.";
  badge.classList.remove("hidden");
}
function clearLocalSourceDir() {
  const dirEl = document.getElementById("setLocalSourceDir");
  if (!dirEl) return;
  dirEl.value = "";
  settingsDirty = true;
  updateLocalSourceBadge();
  saveAdvancedSettings();
}
function isHubNode(n) {
  return n.mode === "hub" || (n.roles || []).includes("hub");
}
function renderCloudflareNodeOptions(nodes) {
  const sel = document.getElementById("advCfNodeId");
  if (!sel) return;
  const list = nodes || [];
  const hub = list.find(isHubNode);
  // keep an unsaved choice while the user edits; otherwise show the saved node
  const previous = cloudflareDirty ? sel.value : savedCloudflareNodeId;
  const hubLabel = hub ? ((hub.hostname || hub.ip || "Hub") + " (Hub)") : "Hub";
  const options = ['<option value="">' + escapeHtml(hubLabel) + '</option>'];
  for (const n of list) {
    if (isHubNode(n)) continue;
    const name = n.hostname || n.node_id;
    const label = n.ip && n.ip !== name ? (name + " (" + n.ip + ")") : name;
    options.push('<option value="' + escapeHtml(n.node_id) + '">' + escapeHtml(label) + '</option>');
  }
  sel.innerHTML = options.join("");
  // "" and the hub node's own id both mean the hub; a node that is gone falls back to the hub
  const wanted = previous && !(hub && previous === hub.node_id) ? previous : "";
  sel.value = wanted;
  if (sel.value !== wanted) sel.value = "";
}
function updateCloudflareFields() {
  document.getElementById("cfFields").classList.toggle("hidden", !document.getElementById("advCfEnabled").checked);
}
function readCloudflareSetup() {
  const val = id => (document.getElementById(id)?.value || "").trim();
  const advanced = {
    cloudflare_enabled: document.getElementById("advCfEnabled").checked ? "true" : "false",
    cloudflare_hostname: val("advCfHostname"),
    cloudflare_node_id: val("advCfNodeId"),
  };
  // blank token keeps the stored one
  if (val("advCfToken")) advanced.cloudflare_tunnel_token = val("advCfToken");
  return advanced;
}
["advCfEnabled", "advCfHostname", "advCfNodeId", "advCfToken"].forEach(id => {
  const el = document.getElementById(id);
  if (!el) return;
  ["input", "change"].forEach(evt => el.addEventListener(evt, () => { cloudflareDirty = true; updateCloudflareFields(); }));
  el.addEventListener("change", () => {
    // a blank token keeps the stored one; only a typed token is saved
    if (id === "advCfToken" && !(el.value || "").trim()) return;
    saveCloudflareSetup();
  });
  el.addEventListener("keydown", e => { if (e.key === "Enter" && el.tagName === "INPUT") { e.preventDefault(); el.blur(); } });
});

function saveCloudflareSetup() {
  return queueAutosave("cloudflare", doSaveCloudflareSetup);
}

async function doSaveCloudflareSetup() {
  if (!cloudflareDirty) return true;
  const tokenInput = document.getElementById("advCfToken");
  const typedToken = ((tokenInput && tokenInput.value) || "").trim();
  showAutosaveMsg("setupMsg", "Saving\u2026", "");
  try {
    await putDeferredSettings({ advanced: readCloudflareSetup() });
    cloudflareDirty = false;
    if (tokenInput && typedToken) tokenInput.value = "";
    showAutosaveMsg("setupMsg", "Saved \u2014 click Apply & Deploy to push it to the nodes", "ok");
    await loadState();
    return true;
  } catch (err) {
    showAutosaveMsg("setupMsg", err.message, "err");
    return false;
  }
}

["nomadEnabled", "nomadUrl", "nomadMeiliPort"].forEach(id => {
  const el = document.getElementById(id);
  if (!el) return;
  ["input", "change"].forEach(evt => el.addEventListener(evt, () => { nomadDirty = true; updateNomadFields(); }));
  el.addEventListener("change", () => { saveNomadSetup(); });
  el.addEventListener("keydown", e => { if (e.key === "Enter" && el.tagName === "INPUT") { e.preventDefault(); el.blur(); } });
});

function nomadSetupAdvanced() {
  const nomad = readNomadSetup();
  return {
    nomad_enabled: nomad.enabled ? "true" : "false",
    nomad_url: nomad.url || "",
    nomad_meilisearch_port: nomad.meilisearch_port || "",
  };
}

function saveNomadSetup() {
  return queueAutosave("nomad", doSaveNomadSetup);
}

async function doSaveNomadSetup() {
  if (!nomadDirty) return true;
  const advanced = nomadSetupAdvanced();
  if (advanced.nomad_enabled === "true" && !advanced.nomad_url) {
    // not saveable yet; Apply & Deploy asks for the address
    return true;
  }
  showAutosaveMsg("setupMsg", "Saving\u2026", "");
  try {
    await putDeferredSettings({ advanced: advanced });
    nomadDirty = false;
    showAutosaveMsg("setupMsg", "Saved \u2014 click Apply & Deploy to push it to the nodes", "ok");
    await loadState();
    return true;
  } catch (err) {
    showAutosaveMsg("setupMsg", err.message, "err");
    return false;
  }
}

function saveSetupModelsAndServices(what) {
  return queueAutosave("setupValues", () => doSaveSetupModelsAndServices(what));
}

async function doSaveSetupModelsAndServices(what) {
  const body = {};
  if (what !== "services") body.models = readSelectedModels();
  if (what !== "models") body.service_settings = readServiceAdvanced();
  showAutosaveMsg("setupMsg", "Saving\u2026", "");
  try {
    const saved = await putDeferredSettings(body);
    if (what !== "models") {
      serviceAdvDirty = false;
      serviceSettings = (saved && saved.service_settings) || serviceSettings;
    }
    showAutosaveMsg("setupMsg", "Saved \u2014 click Apply & Deploy to push it to the nodes", "ok");
    await loadState();
    return true;
  } catch (err) {
    showAutosaveMsg("setupMsg", err.message, "err");
    return false;
  }
}

["input", "change"].forEach(evt => {
  document.getElementById("setupSection").addEventListener(evt, e => {
    const t = e.target;
    if (t.hasAttribute && t.hasAttribute("data-ss")) serviceAdvDirty = true;
    if (evt === "change" && t.getAttribute && (t.getAttribute("data-model-slot") === "llama" || t.getAttribute("data-model-slot") === "instruct_llama")) {
      updateServiceTuningDefaults(t.getAttribute("data-model-slot"));
    }
    if (evt === "change" && t.getAttribute && t.getAttribute("data-model-slot")) saveSetupModelsAndServices("models");
    if (evt === "change" && t.hasAttribute && t.hasAttribute("data-ss")) saveSetupModelsAndServices("services");
  });
  document.getElementById("setupSection").addEventListener("keydown", e => {
    const t = e.target;
    if (e.key === "Enter" && t && t.tagName === "INPUT" && t.hasAttribute("data-ss")) { e.preventDefault(); t.blur(); }
  });
});

document.getElementById("refreshBtn").addEventListener("click", () => loadState());

function nodeLabels(list) {
  return (list || []).map(n => n.hostname || n.node_id || "?").join(", ");
}

document.getElementById("exportSettingsBtn").addEventListener("click", async () => {
  const msg = document.getElementById("backupMsg");
  msg.className = "msg";
  msg.textContent = "Exporting...";
  try {
    const includeSecrets = document.getElementById("exportIncludeSecrets").checked;
    const headers = { "Accept": "application/json" };
    const token = getToken();
    if (token) headers["Authorization"] = "Bearer " + token;
    const res = await fetch("/api/cluster/settings/export" + (includeSecrets ? "?include_secrets=true" : ""), { headers: headers });
    if (res.status === 401) { setToken(""); showLogin(); throw new Error("Unauthorized"); }
    if (!res.ok) throw new Error("Export failed (HTTP " + res.status + ")");
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = "rueckgrat-cluster-settings.json";
    document.body.appendChild(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    msg.className = "msg ok";
    msg.textContent = includeSecrets
      ? "Exported with secrets. Keep the file private."
      : "Exported without secrets.";
  } catch (err) {
    msg.className = "msg err";
    msg.textContent = err.message;
  }
});

document.getElementById("importSettingsBtn").addEventListener("click", () => {
  document.getElementById("importSettingsFile").click();
});

document.getElementById("importSettingsFile").addEventListener("change", async (event) => {
  const input = event.target;
  const file = input.files && input.files[0];
  input.value = "";
  if (!file) return;
  const msg = document.getElementById("backupMsg");
  msg.className = "msg";
  msg.textContent = "Importing " + file.name + "...";
  let parsedDocument;
  try {
    parsedDocument = JSON.parse(await file.text());
  } catch (err) {
    msg.className = "msg err";
    msg.textContent = file.name + " is not valid JSON.";
    return;
  }
  try {
    const res = await apiFetch("/api/cluster/settings/import", { method: "POST", body: JSON.stringify(parsedDocument) });
    setupDirty = false;
    nomadDirty = false;
    cloudflareDirty = false;
    dirtyNodes.clear();
    await loadState();
    const lines = ["Imported settings from " + file.name + "."];
    lines.push("Updated nodes: " + (nodeLabels(res.matched_nodes) || "none") + ".");
    if ((res.unmatched_nodes || []).length) {
      lines.push("Not paired on this Hub (skipped): " + nodeLabels(res.unmatched_nodes) + ".");
    }
    if ((res.secrets_preserved || []).length) {
      lines.push("Kept stored secrets: " + res.secrets_preserved.join(", ") + ".");
    }
    lines.push("Nothing was deployed yet. Review the settings and click Apply & Deploy to push them.");
    msg.className = (res.unmatched_nodes || []).length ? "msg" : "msg ok";
    msg.innerHTML = lines.map(escapeHtml).join("<br>");
  } catch (err) {
    msg.className = "msg err";
    msg.textContent = "Import failed: " + err.message;
  }
});

document.getElementById("settingsForm").addEventListener("input", e => { if (e.target && e.target.id === "advAllowInternetHubManager") return; settingsDirty = true; updateLocalSourceBadge(); });
document.getElementById("settingsForm").addEventListener("change", e => {
  // password fields save only when a new value was typed (blank keeps the stored secret)
  if (e.target && e.target.type === "password" && !(e.target.value || "").trim()) return;
  if (e.target && e.target.id === "advAllowInternetHubManager") return;   // saved on its own, see below
  saveAdvancedSettings();
});
document.getElementById("settingsForm").addEventListener("keydown", e => {
  if (e.key !== "Enter" || !e.target || e.target.tagName !== "INPUT") return;
  e.preventDefault();
  e.target.blur();
});
document.getElementById("settingsForm").addEventListener("submit", e => { e.preventDefault(); saveAdvancedSettings(); });

function saveAdvancedSettings() {
  return queueAutosave("settings", doSaveAdvancedSettings);
}

// #326 LAN-only Hub Management: the switch saves immediately on change and counts at once, no deploy needed
document.getElementById("advAllowInternetHubManager").addEventListener("change", () => {
  queueAutosave("internetHubManager", doSaveInternetHubManager);
});

async function doSaveInternetHubManager() {
  const box = document.getElementById("advAllowInternetHubManager");
  showAutosaveMsg("internetHubManagerMsg", "Saving\u2026", "");
  try {
    const saved = await putDeferredSettings({ allow_internet_hub_manager: box.checked });
    box.checked = saved.allow_internet_hub_manager === true;
    showAutosaveMsg("internetHubManagerMsg", box.checked ? "Saved \u2014 Hub Management can be reached from the internet" : "Saved \u2014 Hub Management is LAN only", "ok");
    return true;
  } catch (err) {
    showAutosaveMsg("internetHubManagerMsg", err.message, "err");
    return false;
  }
}

async function doSaveAdvancedSettings() {
  if (!settingsDirty) return true;
  showAutosaveMsg("settingsMsg", "Saving\u2026", "");
  const val = id => (document.getElementById(id)?.value || "").trim();
  const advanced = {
    signup_mode: val("advSignupMode"),
    hub_port: val("advHubPort"),
    hub_docs: val("advHubDocs"),
    hub_fetch_allow: val("advHubFetchAllow"),
    maintenance_start: val("advMaintStart"),
    maintenance_end: val("advMaintEnd"),
    maintenance_batch: val("advMaintBatch"),
    maintenance_interval: val("advMaintInterval"),
    maintenance_small_batch: val("advMaintSmallBatch"),
    tasks_max: val("advTasksMax"),
    tasks_min_interval: val("advTasksMinInterval"),
    file_share: val("advFileShare"),
    file_share_exclude: val("advFileShareExclude"),
    smb_port: val("advSmbPort"),
    job_worker_calls: val("advJobCalls"),
    job_worker_minutes: val("advJobMinutes"),
    job_worker_json: val("advJobJson"),
    sandbox_runtime: val("advSandboxRuntime"),
    sandbox_idle_minutes: val("advSandboxIdle"),
    sandbox_backup_max_mb: val("advSandboxBackupMb"),
    index_max_kb: val("advIndexMaxKb"),
    camera_event_days: val("advCamEventDays"),
    camera_detection: val("advCamDetection"),
    go2rtc_api_port: val("advGo2rtcPort"),
    caddy_enabled: val("advCaddyEnabled"),
    caddy_https_port: val("advCaddyHttpsPort"),
    caddy_http_port: val("advCaddyHttpPort"),
    caddy_host: val("advCaddyHost"),
    caddy_extra_hosts: val("advCaddyExtraHosts"),
  };
  const hfInput = document.getElementById("advHfToken");
  const hfVal = val("advHfToken");
  if (hfVal) advanced.hf_token = hfVal;
  try {
    await putDeferredSettings({
      default_source_url: val("setSourceUrl"),
      local_source_node_id: val("setLocalSourceNodeId"),
      local_source_dir: val("setLocalSourceDir"),
      advanced: advanced,
    });
    settingsDirty = false;
    if (hfInput && hfVal) hfInput.value = "";
    showAutosaveMsg("settingsMsg", "Saved \u2014 click Apply & Deploy to push it to the nodes", "ok");
    await loadState();
    return true;
  } catch (err) {
    showAutosaveMsg("settingsMsg", err.message, "err");
    return false;
  }
}

document.getElementById("probeForm").addEventListener("submit", async e => {
  e.preventDefault();
  const url = document.getElementById("probeUrl").value.trim();
  const msg = document.getElementById("pairMsg");
  msg.className = "msg";
  msg.textContent = "Probing " + url + "...";
  try {
    const info = await apiFetch("/api/cluster/nodes/probe", {
      method: "POST",
      body: JSON.stringify({ agent_url: url }),
    });
    document.getElementById("probeResult").innerHTML = renderPeerCard(info, "probe");
    msg.textContent = "";
  } catch (err) {
    msg.className = "msg err";
    msg.textContent = err.message;
  }
});

document.getElementById("searchExistingBtn").addEventListener("click", searchExistingNodes);

// #331 buttons of the rendered node and peer cards: their ids and urls go into data attributes (HTML-escaped),
// not into inline onclick JavaScript strings, where an escaped quote would be decoded back before it runs
document.addEventListener("click", e => {
  const btn = e.target.closest("button");
  if (!btn) return;
  if (btn.hasAttribute("data-pair-url")) pairHost(btn.getAttribute("data-pair-url"), btn.getAttribute("data-code-input"));
  else if (btn.hasAttribute("data-cancel-node")) cancelNodeDeploy(btn.getAttribute("data-cancel-node"), btn);
  else if (btn.hasAttribute("data-update-node")) updateAgents(btn.getAttribute("data-update-node"));
  else if (btn.hasAttribute("data-remove-node")) removeNode(btn.getAttribute("data-remove-node"));
  else if (btn.hasAttribute("data-compose-node")) toggleCompose(btn.getAttribute("data-compose-node"));
});

window.onHubLogin = loadState;
setInterval(() => { if (getToken()) loadState(); }, 5000);
setInterval(updateDeployElapsed, 1000);
"""

    def __init__(self, shell: HubShell | None = None) -> None:
        self._shell = shell or HubShell()

    # Two-line field labels must not push their input below the inputs of single-line fields in the same row.
    _STYLES = """
  .grid, .adv-grid { align-items: end; }
  /* NOMAD (Offline Knowledge): host/URL gets the room, Meilisearch port stays compact, labels on one line */
  .nomad-fields { display: flex; flex-wrap: wrap; gap: .6rem; align-items: end; margin-top: .6rem; }
  .nomad-fields > .field { justify-content: flex-end; }
  .nomad-fields > .field > input { width: 100%; box-sizing: border-box; }
  .nomad-fields > .nomad-url-field { flex: 1 1 360px; min-width: 0; }
  .nomad-fields > .nomad-port-field { flex: 0 0 150px; }
  .nomad-fields > .field[style] { flex: 1 1 100%; }
  .nomad-fields > .cf-host-field { flex: 1 1 260px; min-width: 0; }
  .nomad-fields > .cf-addr-field { flex: 0 1 220px; min-width: 150px; }
  .nomad-fields > .cf-addr-field > select { width: 100%; box-sizing: border-box; }
  .nomad-fields > .cf-token-field { flex: 1 1 300px; min-width: 0; }
  .grid > .field, .adv-grid > .field { justify-content: flex-end; }
  .autosave-msg { transition: opacity .6s ease; }
  .autosave-msg.faded { opacity: 0; }
  /* Advanced sections: roomier columns so long labels and placeholders are not cut off; auto-fill keeps a lone field at column width */
  .adv-grid { grid-template-columns: repeat(auto-fill, minmax(230px, 1fr)); gap: .8rem 1rem; align-items: start; }
  .adv-grid > .field { justify-content: flex-start; }
  .adv-grid > .field > input, .adv-grid > .field > select { width: 100%; box-sizing: border-box; }
  .adv-grid > .field-span2 { grid-column: span 2; }
  @media (max-width: 560px) { .adv-grid > .field-span2 { grid-column: auto; } }
  /* checkbox option on its own full-width row below the inputs */
  .adv-check { margin-top: .9rem; display: flex; flex-direction: column; gap: .25rem; align-items: flex-start; }
  .adv-check-row { display: flex; flex-direction: row; align-items: center; gap: .45rem; font-size: .9rem; color: var(--text); cursor: pointer; }
  .adv-check-row > input[type=checkbox] { width: auto; margin: 0; }
  .adv-check-help { font-size: .82rem; padding-left: 1.45rem; }
  a.peer-url { color: inherit; text-decoration: underline; text-underline-offset: 2px; }
  a.peer-url:hover { color: var(--text); }
"""

    def render(self, cluster_name: str = "") -> str:
        return self._shell.render(
            active="cluster",
            styles=self._STYLES,
            title="Cluster",
            cluster_name=cluster_name,
            content=self._CONTENT,
            script=self._SCRIPT,
        )
