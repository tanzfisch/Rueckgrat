from __future__ import annotations

from .hub_shell import HubShell


class AnalyticsPage:
    """Renders the Hub Management Analytics sub-site (/analytics): the usage analytics of the hub's LLM inferences.
    A time range (24h, 7d, 30d, All), a summary strip, the GPU, CPU and RAM utilization per host, and tables of
    the models that dominate, the usage per user and the heaviest conversations."""

    _STYLES = r"""
  .an-head { display: flex; align-items: center; gap: .75rem; flex-wrap: wrap; margin-bottom: .4rem; }
  .an-head h2 { margin: 0; }
  .an-state { font-size: .82rem; color: #4ade80; }
  .an-state.err { color: #f87171; }
  .an-ranges { display: inline-flex; gap: .25rem; margin-left: auto; border: 1px solid var(--border); border-radius: 8px; padding: 2px; background: var(--panel-alt); }
  .an-ranges button { background: transparent; color: var(--muted); border: 0; padding: .3rem .75rem; border-radius: 6px; cursor: pointer; font-size: .84rem; }
  .an-ranges button:hover { color: var(--text); }
  .an-ranges button.active { color: var(--text); background: #1d2636; }
  .an-hint { font-size: .84rem; color: var(--muted); margin: .2rem 0 .9rem; }
  .an-kpis { display: grid; gap: .9rem; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); margin-bottom: 1.25rem; }
  .an-kpi { background: var(--panel); border: 1px solid var(--border); border-radius: 10px; padding: .9rem 1.05rem; }
  .an-kpi .label { color: var(--muted); font-size: .76rem; text-transform: uppercase; letter-spacing: .04em; margin-bottom: .3rem; }
  .an-kpi .value { font-size: 1.4rem; font-weight: 600; font-variant-numeric: tabular-nums; }
  .an-kpi .sub { color: var(--muted); font-size: .8rem; margin-top: .2rem; }
  .an-section h3 { margin: 0 0 .5rem; font-size: 1rem; }
  table.an-table { width: 100%; border-collapse: collapse; font-size: .86rem; }
  table.an-table th, table.an-table td { text-align: left; padding: .4rem .55rem; border-bottom: 1px solid var(--border); vertical-align: middle; }
  table.an-table th { color: var(--muted); font-weight: 500; font-size: .8rem; }
  table.an-table td.num, table.an-table th.num { text-align: right; font-variant-numeric: tabular-nums; }
  .an-empty { color: var(--muted); padding: .5rem 0; font-size: .86rem; }
  .an-share { display: flex; align-items: center; gap: .5rem; min-width: 150px; }
  .an-share .bar { flex: 1; height: 8px; border-radius: 999px; background: #202531; overflow: hidden; }
  .an-share .bar span { display: block; height: 100%; background: var(--accent); border-radius: 999px; }
  .an-share .pct { min-width: 3.4rem; text-align: right; font-variant-numeric: tabular-nums; }
  .an-util { display: flex; align-items: center; justify-content: flex-end; gap: .5rem; }
  .an-util .bar { width: 70px; height: 6px; border-radius: 999px; background: #202531; overflow: hidden; }
  .an-util .bar span { display: block; height: 100%; background: var(--accent); border-radius: 999px; }
  .an-util .pct { min-width: 2.8rem; text-align: right; font-variant-numeric: tabular-nums; }
  .an-model { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: .8rem; }
  .an-muted { color: var(--muted); }
"""

    _CONTENT = r"""    <section id="analyticsHead">
      <div class="an-head">
        <h2>Usage Analytics</h2><span class="an-state" id="anState"></span>
        <div class="an-ranges" id="anRanges" role="group" aria-label="Time range">
          <button type="button" data-range="24h">24h</button>
          <button type="button" data-range="7d" class="active">7d</button>
          <button type="button" data-range="30d">30d</button>
          <button type="button" data-range="all">All</button>
        </div>
      </div>
      <p class="an-hint">Every LLM inference of the hub: which models dominate, which users use the most, and the heaviest conversations.</p>
      <div class="an-kpis" id="anKpis"></div>
    </section>

    <section class="an-section" id="analyticsHosts">
      <h3>Per-Host Utilization</h3>
      <table class="an-table" id="anHosts">
        <thead><tr><th>Host</th><th class="num">Avg GPU %</th><th class="num">Avg CPU %</th><th class="num">Avg RAM %</th><th class="num">Samples</th></tr></thead>
        <tbody><tr><td colspan="5" class="an-empty">Loading...</td></tr></tbody>
      </table>
    </section>

    <section class="an-section" id="analyticsModels">
      <h3>Model Dominance</h3>
      <table class="an-table" id="anModels">
        <thead><tr><th>Model</th><th>Token share</th><th class="num">Calls</th><th class="num">Prompt</th><th class="num">Completion</th><th class="num">Total tokens</th><th class="num">Avg latency</th><th class="num">Avg tokens/s</th><th class="num">Avg GPU %</th></tr></thead>
        <tbody><tr><td colspan="9" class="an-empty">Loading...</td></tr></tbody>
      </table>
    </section>

    <section class="an-section" id="analyticsUsers">
      <h3>Per-User Usage</h3>
      <table class="an-table" id="anUsers">
        <thead><tr><th>User</th><th class="num">Calls</th><th class="num">Prompt</th><th class="num">Completion</th><th class="num">Total tokens</th><th class="num">Avg latency</th><th class="num">Avg tokens/s</th><th>Top model</th><th>Last active</th></tr></thead>
        <tbody><tr><td colspan="9" class="an-empty">Loading...</td></tr></tbody>
      </table>
    </section>

    <section class="an-section" id="analyticsConversations">
      <h3>Heaviest Conversations</h3>
      <table class="an-table" id="anConversations">
        <thead><tr><th>Conversation</th><th>User</th><th class="num">Calls</th><th class="num">Total tokens</th><th class="num">Avg latency</th><th class="num">Avg GPU %</th><th>Top model</th><th>Last active</th></tr></thead>
        <tbody><tr><td colspan="8" class="an-empty">Loading...</td></tr></tbody>
      </table>
    </section>
"""

    _SCRIPT = r"""
let anRange = "7d";
let anRequest = 0;
const AN_EMPTY = "No inferences recorded in this time range yet.";

function anNum(v) {
  if (v === null || v === undefined) return "\u2013";
  return Number(v).toLocaleString();
}

function anFixed(v, digits, suffix) {
  if (v === null || v === undefined) return "\u2013";
  return Number(v).toFixed(digits) + (suffix || "");
}

function anLatency(ms) {
  if (ms === null || ms === undefined) return "\u2013";
  return ms >= 10000 ? (ms / 1000).toFixed(1) + " s" : Math.round(ms) + " ms";
}

function anTime(iso) {
  if (!iso) return "\u2013";
  const d = new Date(iso);
  return isNaN(d.getTime()) ? escapeHtml(iso) : escapeHtml(d.toLocaleString());
}

function anModel(m) {
  return m ? '<span class="an-model">' + escapeHtml(m) + "</span>" : '<span class="an-muted">\u2013</span>';
}

function anUser(row) {
  if (row.username) return escapeHtml(row.username);
  if (row.user_id !== null && row.user_id !== undefined) return '<span class="an-muted">user #' + escapeHtml(row.user_id) + " (deleted)</span>";
  return '<span class="an-muted">System</span>';
}

function anConversation(row) {
  if (row.conversation_id === null || row.conversation_id === undefined) return '<span class="an-muted">Background / system</span>';
  const title = row.title && row.title !== "..." ? row.title : "";
  const id = '<span class="an-muted">#' + escapeHtml(row.conversation_id) + "</span>";
  return title ? escapeHtml(title) + " " + id : "Conversation " + id;
}

function renderAnKpis(s) {
  s = s || {};
  const cards = [
    ["Total Tokens", anNum(s.total_tokens), anNum(s.prompt_tokens) + " prompt \u00b7 " + anNum(s.completion_tokens) + " completion"],
    ["Inference Calls", anNum(s.calls), ""],
    ["Avg Latency", anLatency(s.avg_latency_ms), "per call"],
    ["Avg Tokens/s", anFixed(s.avg_tokens_per_sec, 1), "completion tokens"],
  ];
  document.getElementById("anKpis").innerHTML = cards.map(c =>
    '<div class="an-kpi"><div class="label">' + c[0] + '</div><div class="value">' + c[1] + "</div>" +
    (c[2] ? '<div class="sub">' + c[2] + "</div>" : "") + "</div>").join("");
}

function anFill(tableId, rows, cols, empty) {
  const body = document.querySelector("#" + tableId + " tbody");
  body.innerHTML = rows.length ? rows.join("") : '<tr><td colspan="' + cols + '" class="an-empty">' + escapeHtml(empty) + "</td></tr>";
}

function anUtil(v) {
  if (v === null || v === undefined) return '<span class="an-muted">\u2013</span>';
  const pct = Math.max(0, Math.min(100, Number(v)));
  return '<span class="an-util"><span class="bar"><span style="width:' + pct.toFixed(0) + '%"></span></span>' +
    '<span class="pct">' + pct.toFixed(0) + "%</span></span>";
}

function anRam(h) {
  let cell = anUtil(h.avg_ram_util_pct);
  if (h.avg_ram_used_mb !== null && h.avg_ram_used_mb !== undefined && h.ram_total_mb) {
    cell = '<span title="' + (h.avg_ram_used_mb / 1024).toFixed(1) + " of " + (h.ram_total_mb / 1024).toFixed(1) +
      ' GB">' + cell + "</span>";
  }
  return cell;
}

function renderAnHosts(hosts) {
  anFill("anHosts", (hosts || []).map(h =>
    "<tr><td>" + escapeHtml(h.hostname || h.node_id || "") + '</td><td class="num">' + anUtil(h.avg_gpu_util_pct) +
    '</td><td class="num">' + anUtil(h.avg_cpu_util_pct) + '</td><td class="num">' + anRam(h) +
    '</td><td class="num">' + anNum(h.samples) + "</td></tr>"), 5,
    "No per-host samples in this time range yet. They are taken at the end of each inference.");
}

function renderAnModels(models) {
  anFill("anModels", (models || []).map(m =>
    "<tr><td>" + anModel(m.model) + '</td><td><div class="an-share"><div class="bar"><span style="width:' +
    Math.max(0, Math.min(100, m.token_share_pct || 0)) + '%"></span></div><span class="pct">' + anFixed(m.token_share_pct, 1, "%") +
    '</span></div></td><td class="num">' + anNum(m.calls) + '</td><td class="num">' + anNum(m.prompt_tokens) +
    '</td><td class="num">' + anNum(m.completion_tokens) + '</td><td class="num">' + anNum(m.total_tokens) +
    '</td><td class="num">' + anLatency(m.avg_latency_ms) + '</td><td class="num">' + anFixed(m.avg_tokens_per_sec, 1) +
    '</td><td class="num">' + anFixed(m.avg_gpu_util_pct, 0) + "</td></tr>"), 9, AN_EMPTY);
}

function renderAnUsers(users) {
  anFill("anUsers", (users || []).map(u =>
    "<tr><td>" + anUser(u) + '</td><td class="num">' + anNum(u.calls) + '</td><td class="num">' + anNum(u.prompt_tokens) +
    '</td><td class="num">' + anNum(u.completion_tokens) + '</td><td class="num">' + anNum(u.total_tokens) +
    '</td><td class="num">' + anLatency(u.avg_latency_ms) + '</td><td class="num">' + anFixed(u.avg_tokens_per_sec, 1) +
    "</td><td>" + anModel(u.top_model) + "</td><td>" + anTime(u.last_active) + "</td></tr>"), 9, AN_EMPTY);
}

function renderAnConversations(conversations) {
  anFill("anConversations", (conversations || []).map(c =>
    "<tr><td>" + anConversation(c) + "</td><td>" + anUser(c) + '</td><td class="num">' + anNum(c.calls) +
    '</td><td class="num">' + anNum(c.total_tokens) + '</td><td class="num">' + anLatency(c.avg_latency_ms) +
    '</td><td class="num">' + anFixed(c.avg_gpu_util_pct, 0) + "</td><td>" + anModel(c.top_model) + "</td><td>" +
    anTime(c.last_active) + "</td></tr>"), 8, AN_EMPTY);
}

async function loadAnalytics() {
  const state = document.getElementById("anState");
  const request = ++anRequest;
  state.className = "an-state";
  state.textContent = "Loading...";
  try {
    const data = await apiFetch("/api/cluster/analytics?range=" + encodeURIComponent(anRange));
    showApp();
    if (request !== anRequest) return;     // a newer range was chosen meanwhile
    renderAnKpis(data.summary);
    renderAnHosts(data.hosts);
    renderAnModels(data.models);
    renderAnUsers(data.users);
    renderAnConversations(data.conversations);
    state.textContent = "";
  } catch (e) {
    if (request !== anRequest || e.message === "Unauthorized") return;
    state.className = "an-state err";
    state.textContent = e.message;
  }
}

document.querySelectorAll("#anRanges button").forEach(button => {
  button.addEventListener("click", () => {
    anRange = button.dataset.range;
    document.querySelectorAll("#anRanges button").forEach(b => b.classList.toggle("active", b === button));
    loadAnalytics();
  });
});

window.onHubLogin = () => { loadAnalytics(); };
"""

    def __init__(self, shell: HubShell | None = None) -> None:
        self._shell = shell or HubShell()

    def render(self, cluster_name: str = "") -> str:
        return self._shell.render(
            active="analytics",
            title="Analytics",
            cluster_name=cluster_name,
            content=self._CONTENT,
            styles=self._STYLES,
            script=self._SCRIPT,
        )
