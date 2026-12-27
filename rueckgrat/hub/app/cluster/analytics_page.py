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
  .an-table-wrap { overflow-x: auto; max-width: 100%; }
  table.an-table th { color: var(--muted); font-weight: 500; font-size: .8rem; }
  table.an-table td.num, table.an-table th.num { text-align: right; font-variant-numeric: tabular-nums; }
  .an-empty { color: var(--muted); padding: .5rem 0; font-size: .86rem; }
  .an-share { display: flex; align-items: center; gap: .5rem; min-width: 150px; }
  .an-share .bar { flex: 1; height: 8px; border-radius: 999px; background: #202531; overflow: hidden; }
  .an-share .bar span { display: block; height: 100%; background: var(--accent); border-radius: 999px; }
  .an-share .pct { min-width: 3.4rem; text-align: right; font-variant-numeric: tabular-nums; }
  .an-hosts-head { display: flex; align-items: center; gap: .75rem; flex-wrap: wrap; margin-bottom: .5rem; }
  .an-hosts-head h3 { margin: 0; }
  .an-hosts-head .an-ranges { margin-left: auto; }
  .an-metric { display: inline-flex; align-items: flex-start; justify-content: flex-end; gap: .6rem; max-width: 100%; }
  .an-metric-nums { display: flex; flex-direction: column; align-items: flex-end; justify-content: center; gap: .18rem; min-width: 4.8rem; min-height: 40px; font-variant-numeric: tabular-nums; line-height: 1.2; white-space: nowrap; }
  .an-metric-val { display: inline-flex; align-items: baseline; gap: .25rem; }
  .an-metric-val.now { color: var(--text); font-weight: 600; }
  .an-metric-val.avg { color: var(--muted); font-size: .8rem; }
  .an-metric-val .lbl { color: var(--muted); font-weight: 400; font-size: .72rem; }
  .an-spark { width: clamp(90px, 14vw, 180px); }
  .an-spark-plot { position: relative; }
  .an-spark svg { display: block; width: 100%; height: 40px; background: #0f131b; border-radius: 4px; }
  .an-spark .scale { position: absolute; right: 3px; font-size: 8px; line-height: 1; color: var(--muted); opacity: .8; pointer-events: none; }
  .an-spark .scale.hi { top: 1px; }
  .an-spark .scale.lo { bottom: 1px; }
  .an-spark-times { display: flex; justify-content: space-between; gap: .25rem; color: var(--muted); font-size: .62rem; line-height: 1.2; margin-top: 1px; font-variant-numeric: tabular-nums; white-space: nowrap; overflow: hidden; }
  .an-spark .line { fill: none; stroke: var(--accent); stroke-width: 1.5; stroke-linejoin: round; stroke-linecap: round; vector-effect: non-scaling-stroke; }
  .an-spark .dot { fill: var(--accent); }
  .an-spark .grid { stroke: var(--border); stroke-width: 1; vector-effect: non-scaling-stroke; }
  .an-spark .grid.mid { stroke-dasharray: 2 3; }
  .an-spark .hit { fill: transparent; }
  .an-spark .hit:hover { fill: rgba(255, 255, 255, .05); }
  .an-spark-empty { position: absolute; inset: 0; display: flex; align-items: center; justify-content: center; color: var(--muted); font-size: .68rem; pointer-events: none; }
  @media (max-width: 768px) {
    .an-spark { width: clamp(64px, 16vw, 140px); }
    #anHosts th, #anHosts td { padding: .4rem .35rem; }
    .an-metric { gap: .4rem; }
    .an-metric-nums { min-width: 3.8rem; }
    #anHosts td:first-child { overflow-wrap: break-word; }
  }
  @media (max-width: 560px) {
    #anHosts { table-layout: fixed; }
    #anHosts th:first-child { width: 22%; }
    #anHosts th, #anHosts td { padding: .35rem .2rem; font-size: .76rem; }
    .an-spark { width: 42px; }
    .an-metric { gap: .25rem; }
    .an-metric-nums { min-width: 2.6rem; }
    .an-metric-val .lbl { display: none; }
    .an-spark-times { font-size: .52rem; flex-direction: column; align-items: flex-start; gap: 0; }
    .an-spark-times span:last-child { align-self: flex-end; }
    .an-spark .scale { display: none; }
  }
  .an-model { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: .8rem; }
  .an-muted { color: var(--muted); }
"""

    _CONTENT = r"""    <section id="analyticsHead">
      <div class="an-head">
        <h2>{{i18n:analytics.title}}</h2><span class="an-state" id="anState"></span>
        <div class="an-ranges" id="anRanges" role="group" aria-label="{{i18n:analytics.time_range}}">
          <button type="button" data-range="24h">24h</button>
          <button type="button" data-range="7d" class="active">7d</button>
          <button type="button" data-range="30d">30d</button>
          <button type="button" data-range="all">{{i18n:common.all}}</button>
        </div>
      </div>
      <p class="an-hint">{{i18n:analytics.hint}}</p>
      <div class="an-kpis" id="anKpis"></div>
    </section>

    <section class="an-section" id="analyticsHosts">
      <div class="an-hosts-head">
        <h3>{{i18n:analytics.per_host}}</h3>
        <div class="an-ranges" id="anHostRanges" role="group" aria-label="{{i18n:analytics.host_window}}">
          <button type="button" data-hours="1" class="active">1h</button>
          <button type="button" data-hours="6">6h</button>
          <button type="button" data-hours="12">12h</button>
          <button type="button" data-hours="24">24h</button>
        </div>
      </div>
      <div class="an-table-wrap">
      <table class="an-table" id="anHosts">
        <thead><tr><th>{{i18n:analytics.col_host}}</th><th class="num">GPU</th><th class="num">CPU</th><th class="num">RAM</th></tr></thead>
        <tbody><tr><td colspan="4" class="an-empty">{{i18n:common.loading}}</td></tr></tbody>
      </table>
      </div>
    </section>

    <section class="an-section" id="analyticsModels">
      <h3>{{i18n:analytics.model_dominance}}</h3>
      <div class="an-table-wrap">
      <table class="an-table" id="anModels">
        <thead><tr><th>{{i18n:analytics.col_model}}</th><th>{{i18n:analytics.col_token_share}}</th><th class="num">{{i18n:analytics.col_calls}}</th><th class="num">{{i18n:analytics.col_prompt}}</th><th class="num">{{i18n:analytics.col_completion}}</th><th class="num">{{i18n:analytics.col_total_tokens}}</th><th class="num">{{i18n:analytics.col_avg_latency}}</th><th class="num">{{i18n:analytics.col_avg_tps}}</th><th class="num">{{i18n:analytics.col_avg_gpu}}</th></tr></thead>
        <tbody><tr><td colspan="9" class="an-empty">{{i18n:common.loading}}</td></tr></tbody>
      </table>
      </div>
    </section>

    <section class="an-section" id="analyticsUsers">
      <h3>{{i18n:analytics.per_user}}</h3>
      <div class="an-table-wrap">
      <table class="an-table" id="anUsers">
        <thead><tr><th>{{i18n:analytics.col_user}}</th><th class="num">{{i18n:analytics.col_calls}}</th><th class="num">{{i18n:analytics.col_prompt}}</th><th class="num">{{i18n:analytics.col_completion}}</th><th class="num">{{i18n:analytics.col_total_tokens}}</th><th class="num">{{i18n:analytics.col_avg_latency}}</th><th class="num">{{i18n:analytics.col_avg_tps}}</th><th>{{i18n:analytics.col_top_model}}</th><th>{{i18n:analytics.col_last_active}}</th></tr></thead>
        <tbody><tr><td colspan="9" class="an-empty">{{i18n:common.loading}}</td></tr></tbody>
      </table>
      </div>
    </section>

    <section class="an-section" id="analyticsConversations">
      <h3>{{i18n:analytics.heaviest_convs}}</h3>
      <div class="an-table-wrap">
      <table class="an-table" id="anConversations">
        <thead><tr><th>{{i18n:analytics.col_conversation}}</th><th>{{i18n:analytics.col_user}}</th><th class="num">{{i18n:analytics.col_calls}}</th><th class="num">{{i18n:analytics.col_total_tokens}}</th><th class="num">{{i18n:analytics.col_avg_latency}}</th><th class="num">{{i18n:analytics.col_avg_gpu}}</th><th>{{i18n:analytics.col_top_model}}</th><th>{{i18n:analytics.col_last_active}}</th></tr></thead>
        <tbody><tr><td colspan="8" class="an-empty">{{i18n:common.loading}}</td></tr></tbody>
      </table>
      </div>
    </section>
"""

    _SCRIPT = r"""
let anRange = "7d";
let anRequest = 0;
let anHosts = [];
let anHistory = null;
let anHostHours = 1;
let anHistoryRequest = 0;
const AN_EMPTY = tr("analytics.empty");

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
  // one unit everywhere: seconds with one decimal (below 0.1 s shown as "< 0.1 s")
  if (ms > 0 && ms < 100) return "< 0.1 s";
  return (ms / 1000).toFixed(1) + " s";
}

function anTime(iso) {
  if (!iso) return "\u2013";
  const d = new Date(iso);
  return isNaN(d.getTime()) ? escapeHtml(iso) : escapeHtml(d.toLocaleString());
}

function anModelName(m) {
  // "/models/llm/Name/IQ3_S/Name-00001-of-00002.gguf" -> "Name"
  let name = String(m).split("/").filter(Boolean).pop() || String(m);
  name = name.replace(/\.gguf$/i, "").replace(/-\d{5}-of-\d{5}$/, "");
  return name;
}

function anModel(m) {
  return m ? '<span class="an-model" title="' + escapeHtml(m) + '">' + escapeHtml(anModelName(m)) + "</span>" : '<span class="an-muted">\u2013</span>';
}

function anUser(row) {
  if (row.username) return escapeHtml(row.username);
  if (row.user_id !== null && row.user_id !== undefined) return '<span class="an-muted">' + escapeHtml(tr("analytics.user_deleted", { id: row.user_id })) + "</span>";
  return '<span class="an-muted">' + escapeHtml(tr("common.system")) + "</span>";
}

function anConversation(row) {
  if (row.conversation_id === null || row.conversation_id === undefined) return '<span class="an-muted">' + escapeHtml(tr("analytics.bg_system")) + "</span>";
  const title = row.title && row.title !== "..." ? row.title : "";
  const id = '<span class="an-muted">#' + escapeHtml(row.conversation_id) + "</span>";
  return title ? escapeHtml(title) + " " + id : tr("analytics.conversation", { id: id });
}

function renderAnKpis(s) {
  s = s || {};
  const cards = [
    [tr("analytics.kpi_total_tokens"), anNum(s.total_tokens), tr("analytics.prompt_completion", { prompt: anNum(s.prompt_tokens), completion: anNum(s.completion_tokens) })],
    [tr("analytics.kpi_calls"), anNum(s.calls), ""],
    [tr("analytics.kpi_avg_latency"), anLatency(s.avg_latency_ms), tr("analytics.kpi_per_call")],
    [tr("analytics.kpi_avg_tps"), anFixed(s.avg_tokens_per_sec, 1), tr("analytics.kpi_completion_tokens")],
  ];
  document.getElementById("anKpis").innerHTML = cards.map(c =>
    '<div class="an-kpi"><div class="label">' + c[0] + '</div><div class="value">' + c[1] + "</div>" +
    (c[2] ? '<div class="sub">' + c[2] + "</div>" : "") + "</div>").join("");
}

function anFill(tableId, rows, cols, empty) {
  const body = document.querySelector("#" + tableId + " tbody");
  body.innerHTML = rows.length ? rows.join("") : '<tr><td colspan="' + cols + '" class="an-empty">' + escapeHtml(empty) + "</td></tr>";
}

function anPct(v) {
  if (v === null || v === undefined) return null;
  return Math.max(0, Math.min(100, Number(v))).toFixed(0) + "%";
}

function anRamTitle(h) {
  if (h.avg_ram_used_mb !== null && h.avg_ram_used_mb !== undefined && h.ram_total_mb) {
    return (h.avg_ram_used_mb / 1024).toFixed(1) + " of " + (h.ram_total_mb / 1024).toFixed(1) + " GB";
  }
  return "";
}

function anHistoryHost(h) {
  if (!anHistory || !Array.isArray(anHistory.hosts)) return null;
  return anHistory.hosts.find(x => x.node_id === h.node_id) || null;
}

function anClock(iso) {
  const d = iso ? new Date(iso) : null;
  if (!d || isNaN(d.getTime())) return "";
  return d.toLocaleTimeString(RG_LANG, { hour: "2-digit", minute: "2-digit", hour12: false });
}

function anSpark(values, metric) {
  // mini 0-100 % line of one host and metric over the chosen window; gaps (buckets without a sample) break the line
  const buckets = Array.isArray(anHistory.buckets) ? anHistory.buckets : [];
  const W = 180, H = 40, pad = 3;
  const n = Math.max(1, buckets.length);
  const slot = W / n;
  const xOf = i => (i + 0.5) * slot;
  const yOf = v => pad + (1 - Math.max(0, Math.min(100, v)) / 100) * (H - 2 * pad);
  let svg = '<line class="grid" x1="0" y1="' + yOf(100).toFixed(1) + '" x2="' + W + '" y2="' + yOf(100).toFixed(1) + '"></line>' +
    '<line class="grid mid" x1="0" y1="' + yOf(50).toFixed(1) + '" x2="' + W + '" y2="' + yOf(50).toFixed(1) + '"></line>' +
    '<line class="grid" x1="0" y1="' + yOf(0).toFixed(1) + '" x2="' + W + '" y2="' + yOf(0).toFixed(1) + '"></line>';
  let segment = [];
  let drawn = 0;
  const flush = () => {
    if (segment.length > 1) {
      svg += '<polyline class="line" points="' + segment.join(" ") + '"></polyline>';
    } else if (segment.length === 1) {
      const xy = segment[0].split(",");
      svg += '<circle class="dot" cx="' + xy[0] + '" cy="' + xy[1] + '" r="1.8"></circle>';
    }
    segment = [];
  };
  for (let i = 0; i < n; i++) {
    const v = values ? values[i] : null;
    if (v === null || v === undefined) { flush(); continue; }
    segment.push(xOf(i).toFixed(1) + "," + yOf(Number(v)).toFixed(1));
    drawn++;
  }
  flush();
  const bucketMs = (Number(anHistory.bucket_seconds) || 0) * 1000;
  for (let i = 0; i < n; i++) {
    const v = values ? values[i] : null;
    const start = buckets[i] ? new Date(buckets[i]) : null;
    const time = start && !isNaN(start.getTime())
      ? anClock(new Date(start.getTime() + bucketMs / 2).toISOString()) : "";
    const tip = v === null || v === undefined
      ? tr("analytics.history_tip_none", { metric: metric, time: time })
      : tr("analytics.history_tip", { metric: metric, value: Math.round(Number(v)), time: time });
    svg += '<rect class="hit" x="' + (i * slot).toFixed(1) + '" y="0" width="' + slot.toFixed(1) + '" height="' + H +
      '"><title>' + escapeHtml(tip) + "</title></rect>";
  }
  const first = buckets.length ? anClock(buckets[0]) : "";
  const last = anClock(anHistory.end);
  return '<div class="an-spark"><div class="an-spark-plot">' +
    '<svg viewBox="0 0 ' + W + ' ' + H + '" preserveAspectRatio="none" role="img" aria-label="' + escapeHtml(metric) + '">' + svg + "</svg>" +
    '<span class="scale hi">100</span><span class="scale lo">0</span>' +
    (drawn ? "" : '<span class="an-spark-empty">' + escapeHtml(tr("analytics.history_none")) + "</span>") +
    '</div><div class="an-spark-times"><span>' + escapeHtml(first) + "</span><span>" + escapeHtml(last) + "</span></div></div>";
}

function anMetricCell(h, metric, label, title) {
  const avg = anPct(h["avg_" + metric + "_util_pct"]);
  const series = anHistory ? anHistoryHost(h) : null;
  const values = series ? series[metric] : null;
  const reported = Array.isArray(values) && values.some(v => v !== null && v !== undefined);
  let curRaw = h["current_" + metric + "_util_pct"];
  if ((curRaw === null || curRaw === undefined) && reported) {
    for (let i = values.length - 1; i >= 0; i--) {
      if (values[i] !== null && values[i] !== undefined) { curRaw = values[i]; break; }
    }
  }
  const cur = anPct(curRaw);
  if (!reported && avg === null && cur === null) {
    return '<td class="num"></td>';      // host has no GPU or does not report this metric: clean empty space
  }
  const graph = anHistory ? anSpark(values, label) : "";
  const lines = [];
  if (cur !== null) {
    lines.push('<span class="an-metric-val now">' + cur + '<span class="lbl">' + escapeHtml(tr("analytics.util_now")) + "</span></span>");
  }
  if (avg !== null) {
    lines.push('<span class="an-metric-val avg">' + avg + '<span class="lbl">' + escapeHtml(tr("analytics.util_avg")) + "</span></span>");
  }
  const tip = title ? ' title="' + escapeHtml(title) + '"' : "";
  return '<td class="num"><div class="an-metric">' + graph + '<div class="an-metric-nums"' + tip + ">" + lines.join("") + "</div></div></td>";
}

function renderAnHosts(hosts) {
  anHosts = hosts || [];
  anFill("anHosts", anHosts.map(h =>
    "<tr><td>" + escapeHtml(h.hostname || h.node_id || "").replace(/\./g, ".<wbr>") + "</td>" +
    anMetricCell(h, "gpu", "GPU", "") +
    anMetricCell(h, "cpu", "CPU", "") +
    anMetricCell(h, "ram", "RAM", anRamTitle(h)) +
    "</tr>"), 4,
    tr("analytics.empty_hosts"));
}

async function loadAnHistory() {
  const request = ++anHistoryRequest;
  try {
    const data = await apiFetch("/api/cluster/analytics/hosts?hours=" + encodeURIComponent(anHostHours));
    if (request !== anHistoryRequest) return;     // a newer window was chosen meanwhile
    anHistory = data;
    renderAnHosts(anHosts);
  } catch (e) {
    if (request !== anHistoryRequest || e.message === "Unauthorized") return;
    anHistory = null;
  }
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
  state.textContent = tr("common.loading");
  try {
    const data = await apiFetch("/api/cluster/analytics?range=" + encodeURIComponent(anRange));
    showApp();
    if (request !== anRequest) return;     // a newer range was chosen meanwhile
    renderAnKpis(data.summary);
    renderAnHosts(data.hosts);
    loadAnHistory();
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

document.querySelectorAll("#anHostRanges button").forEach(button => {
  button.addEventListener("click", () => {
    anHostHours = Number(button.dataset.hours) || 1;
    document.querySelectorAll("#anHostRanges button").forEach(b => b.classList.toggle("active", b === button));
    loadAnHistory();
  });
});

window.onHubLogin = () => { loadAnalytics(); };
"""

    def __init__(self, shell: HubShell | None = None) -> None:
        self._shell = shell or HubShell()

    def render(self, cluster_name: str = "", lang: str = "en") -> str:
        return self._shell.render(
            active="analytics",
            title="Analytics",
            title_key="nav.analytics",
            cluster_name=cluster_name,
            lang=lang,
            content=self._CONTENT,
            styles=self._STYLES,
            script=self._SCRIPT,
        )
