"""Hub Management Cluster page: loading cluster state must not fail with "setVal is not defined", and a
discovered node must leave the pairing list once Approve & Pair succeeds."""
from __future__ import annotations

import re
import shutil
import subprocess

import pytest

from app.cluster.cluster_page import ClusterPage


def _page_script() -> str:
    scripts = re.findall(r"<script>(.*?)</script>", ClusterPage().render(), re.S)
    assert len(scripts) == 1
    return scripts[0]


def _run_page(tmp_path, scenario: str) -> dict[str, str]:
    gjs = shutil.which("gjs")
    if not gjs:
        pytest.skip("gjs is not installed")
    script = tmp_path / "cluster_page.js"
    script.write_text(
        _DOM_STUB
        + "var __scenario = " + repr(scenario).replace("'", '"') + ";\n"
        + _FETCH_STUB
        + _page_script()
        + _SCENARIO
    )
    proc = subprocess.run([gjs, str(script)], capture_output=True, text=True, timeout=60)
    out: dict[str, str] = {}
    for line in proc.stdout.splitlines():
        if "=" not in line or line.startswith("ERR="):
            continue
        for part in re.split(r" (?=[A-Z_]+=)", line):
            key, value = part.split("=", 1)
            out[key] = value
    assert "ERR=" not in proc.stdout, proc.stdout
    assert proc.returncode == 0, proc.stderr
    return out


def test_cluster_page_loads_state_without_undefined_helpers(tmp_path):
    out = _run_page(tmp_path, "pair")
    assert "setVal is not defined" not in out["NODES_AFTER_LOAD"]
    assert "is not defined" not in out["NODES_AFTER_LOAD"]
    assert "No paired nodes yet" in out["NODES_AFTER_LOAD"]
    # renderSettings filled the advanced fields through the shared setVal helper
    assert out["ADV_HUB_PORT"] == "14223"


def test_paired_discovered_node_leaves_pairing_list(tmp_path):
    out = _run_page(tmp_path, "pair")
    assert out["ROWS_BEFORE"] == "1"
    # the Approve & Pair button and code input are disabled while pairing, so a second click sends nothing
    assert out["BTN_DISABLED_INFLIGHT"] == "true"
    assert out["INPUT_DISABLED_INFLIGHT"] == "true"
    assert out["PAIR_CALLS"] == "1"
    assert out["MSG"].startswith("Paired https://192.168.2.239:8443")
    assert out["ROWS_AFTER"] == "0"
    assert "Approve" not in out["PEERS_HTML"]
    assert "is not defined" not in out["NODES_AFTER_PAIR"]


def test_failed_pairing_reenables_approve_button(tmp_path):
    out = _run_page(tmp_path, "fail")
    assert out["MSG_CLASS"] == "msg err"
    assert out["ROWS_AFTER"] == "1"
    assert out["BTN_DISABLED"] == "false"
    assert out["INPUT_DISABLED"] == "false"
    assert out["PAIR_CALLS"] == "1"


_DOM_STUB = r"""
// minimal DOM stub for running the Cluster page script under gjs
var __els = {};
var __all = [];
function El(id, tag) {
  this.id = id || ""; this.tagName = (tag || "div").toUpperCase();
  this.value = ""; this.checked = false; this.disabled = false; this.textContent = ""; this._html = "";
  this.placeholder = ""; this.open = false; this.style = {}; this.dataset = {}; this.children = []; this.parent = null;
  this.attrs = {}; this.listeners = {};
  var self = this;
  this.classList = { _s: new Set(), add: function(c){this._s.add(c)}, remove: function(c){this._s.delete(c)}, toggle: function(c,f){ if (f===undefined) f=!this._s.has(c); if(f) this._s.add(c); else this._s.delete(c); return f; }, contains: function(c){return this._s.has(c)} };
}
El.prototype.addEventListener = function(t, f) { (this.listeners[t] = this.listeners[t] || []).push(f); };
El.prototype.removeEventListener = function() {};
El.prototype.setAttribute = function(k, v) { this.attrs[k] = String(v); };
El.prototype.getAttribute = function(k) { return k in this.attrs ? this.attrs[k] : null; };
El.prototype.hasAttribute = function(k) { return k in this.attrs; };
El.prototype.removeAttribute = function(k) { delete this.attrs[k]; };
El.prototype.appendChild = function(c) { c.parent = this; this.children.push(c); return c; };
El.prototype.remove = function() { if (this.parent) { var i = this.parent.children.indexOf(this); if (i >= 0) this.parent.children.splice(i, 1); this.parent = null; } };
El.prototype.focus = function() { document.activeElement = this; };
El.prototype.blur = function() { document.activeElement = document.body; };
El.prototype.select = function() {};
El.prototype.scrollIntoView = function() {};
El.prototype.closest = function(sel) { var n = this; while (n) { if (n.matches && n.matches(sel)) return n; n = n.parent; } return null; };
El.prototype.contains = function(o) { var n = o; while (n) { if (n === this) return true; n = n.parent; } return false; };
El.prototype.matches = function(sel) {
  var self = this;
  return sel.split(",").some(function(s) {
    s = s.trim();
    var m;
    if ((m = s.match(/^#([\w-]+)$/))) return self.id === m[1];
    if ((m = s.match(/^\.([\w-]+)$/))) return self.classList._s.has(m[1]);
    if ((m = s.match(/^(\w+)$/))) return self.tagName === m[1].toUpperCase();
    if ((m = s.match(/^(\w*)\[([\w-]+)(?:\^?="?([^"]*)"?)?\]$/))) {
      if (m[1] && self.tagName !== m[1].toUpperCase()) return false;
      if (!(m[2] in self.attrs)) return false;
      if (s.indexOf("^=") >= 0) return self.attrs[m[2]].indexOf(m[3]) === 0;
      return true;
    }
    if ((m = s.match(/^details\[data-node\]$/))) return false;
    return false;
  });
};
El.prototype.querySelectorAll = function(sel) { return descendants(this).filter(function(e) { return e.matches(sel); }); };
El.prototype.querySelector = function(sel) { return this.querySelectorAll(sel)[0] || null; };
function descendants(root) { var out = []; root.children.forEach(function(c) { out.push(c); descendants(c).forEach(function(d){ out.push(d); }); }); return out; }
function decode(s) { return s.replace(/&quot;/g, '"').replace(/&#x27;/g, "'").replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&middot;/g, "·").replace(/&amp;/g, "&"); }
function parseHtml(html, parent) {
  parent.children.forEach(function(c){ c.parent = null; });
  parent.children = [];
  var re = /<(\/?)([a-zA-Z][\w-]*)((?:\s+[\w-]+(?:=(?:"[^"]*"|'[^']*'))?)*)\s*(\/?)>|([^<]+)/g;
  var m; var stack = [parent];
  while ((m = re.exec(html))) {
    if (m[5] !== undefined) continue;
    var tag = m[2].toLowerCase();
    if (m[1]) { if (stack.length > 1) stack.pop(); continue; }
    var el = new El("", tag);
    var ar = /([\w-]+)(?:=(?:"([^"]*)"|'([^']*)'))?/g; var a;
    while ((a = ar.exec(m[3] || ""))) {
      var v = a[2] !== undefined ? a[2] : (a[3] !== undefined ? a[3] : "");
      v = decode(v);
      if (a[1] === "id") { el.id = v; __els[v] = el; }
      else if (a[1] === "class") v.split(/\s+/).forEach(function(c){ if (c) el.classList._s.add(c); });
      else el.attrs[a[1]] = v;
    }
    if ("value" in el.attrs) el.value = el.attrs.value;
    var top = stack[stack.length - 1];
    el.parent = top; top.children.push(el); __all.push(el);
    if (!m[4] && ["input","br","img","hr"].indexOf(tag) < 0) stack.push(el);
  }
}
Object.defineProperty(El.prototype, "innerHTML", {
  get: function() { return this._html; },
  set: function(h) { this._html = String(h); parseHtml(this._html, this); }
});
Object.defineProperty(El.prototype, "outerHTML", { get: function() { return this._html; } });
var document = {
  body: new El("body", "body"),
  activeElement: null,
  title: "",
  listeners: {},
  getElementById: function(id) { if (!__els[id]) { __els[id] = new El(id); } return __els[id]; },
  querySelectorAll: function(sel) { return __all.filter(function(e) { return e.parent && e.matches(sel); }); },
  querySelector: function(sel) { return this.querySelectorAll(sel)[0] || null; },
  addEventListener: function(t, f) { (this.listeners[t] = this.listeners[t] || []).push(f); },
  createElement: function(t) { return new El("", t); },
  documentElement: new El("html", "html"),
};
document.activeElement = document.body;
var __store = {};
var localStorage = { getItem: function(k){ return k in __store ? __store[k] : null; }, setItem: function(k,v){ __store[k] = String(v); }, removeItem: function(k){ delete __store[k]; } };
var sessionStorage = localStorage;
var window = { location: { origin: "https://hub.local", href: "https://hub.local/cluster", search: "", pathname: "/cluster", hash: "" }, localStorage: localStorage, addEventListener: function(){}, matchMedia: function(){ return { matches: false, addEventListener: function(){} }; }, history: { replaceState: function(){} }, getSelection: function(){ return null; } };
var navigator = { language: "en", clipboard: { writeText: function(){ return Promise.resolve(); } } };
function setTimeout(f, t) { return 0; }
function setInterval(f, t) { return 0; }
function clearTimeout() {}
function clearInterval() {}
var CSS = { escape: function(v) { return String(v); } };
function alert() {}
function confirm() { return true; }
"""

_FETCH_STUB = r"""var __calls = [];
var __pairFail = false;
var peer = { node_id: "n239", hostname: "rueckgrat.image", ip: "192.168.2.239", port: 8443, agent_url: "https://192.168.2.239:8443", mode: "unpaired", hardware: {} };
var __paired = false;
function fetch(url, opts) {
  opts = opts || {};
  __calls.push((opts.method || "GET") + " " + url);
  var data = {};
  if (url.indexOf("/api/cluster/nodes/pair") === 0) {
    if (__pairFail) return Promise.resolve({ ok: false, status: 400, text: function(){ return Promise.resolve(JSON.stringify({detail: "bad code"})); } });
    __paired = true;
  } else if (url.indexOf("/api/cluster/nodes") === 0) {
    data = { nodes: [], settings: { advanced: {} }, discovered_peers: (__paired && !__stale) ? [] : [peer] };
  }
  return Promise.resolve({ ok: true, status: 200, text: function(){ return Promise.resolve(JSON.stringify(data)); } });
}
var __stale = false;
var __failNodes = false;
var __nodes = null;
var __pendingNodes = [];
var __holdNodes = false;
function __nodesResponse() {
  if (__failNodes) return Promise.reject(new TypeError("Failed to fetch"));
  var data = { nodes: __nodes || [], settings: { advanced: {} }, discovered_peers: (__paired && !__stale) ? [] : [peer] };
  return Promise.resolve({ ok: true, status: 200, text: function(){ return Promise.resolve(JSON.stringify(data)); } });
}
var __fetchOrig = fetch;
fetch = function(url, opts) {
  if (url.indexOf("/api/cluster/nodes/pair") !== 0 && url.indexOf("/api/cluster/nodes") === 0 && (__nodes !== null || __failNodes || __holdNodes)) {
    __calls.push("GET " + url);
    if (__holdNodes) return new Promise(function(resolve) { __pendingNodes.push(function() { resolve(__nodesResponse()); }); });
    return __nodesResponse();
  }
  return __fetchOrig(url, opts);
};
"""

_SCENARIO = r"""
async function settle() { for (var i = 0; i < 40; i++) await Promise.resolve(); }
function rows() { return document.getElementById("peersList").querySelectorAll(".peer-row").length; }
function pairCalls() { return __calls.filter(function(c) { return c.indexOf("POST /api/cluster/nodes/pair") === 0; }).length; }
(async function() {
  await settle();
  // loading cluster state renders settings without ReferenceError
  await loadState();
  await settle();
  print("NODES_AFTER_LOAD=" + document.getElementById("nodesList").innerHTML);
  print("ADV_HUB_PORT=" + document.getElementById("advHubPort").value);
  // the discovered node shows up via "Search for existing nodes"
  await searchExistingNodes();
  await settle();
  print("ROWS_BEFORE=" + rows());
  var btn = document.querySelectorAll("button[data-pair-url]")[0];
  var url = btn.getAttribute("data-pair-url"), cid = btn.getAttribute("data-code-input");
  var inp = document.getElementById(cid);
  inp.value = "723976";
  inp.focus();
  if (__scenario === "fail") {
    __pairFail = true;
    await pairHost(url, cid);
    await settle();
    var b2 = document.querySelectorAll("button[data-pair-url]")[0];
    print("MSG_CLASS=" + document.getElementById("pairMsg").className);
    print("ROWS_AFTER=" + rows());
    print("BTN_DISABLED=" + b2.disabled + " INPUT_DISABLED=" + document.getElementById(cid).disabled);
  } else {
    var p = pairHost(url, cid);
    print("BTN_DISABLED_INFLIGHT=" + btn.disabled + " INPUT_DISABLED_INFLIGHT=" + inp.disabled);
    pairHost(url, cid); // accidental second click while the first request is in flight
    await p;
    await settle();
    print("MSG=" + document.getElementById("pairMsg").textContent);
    print("ROWS_AFTER=" + rows());
    print("PEERS_HTML=" + document.getElementById("peersList").innerHTML);
  }
  print("PAIR_CALLS=" + pairCalls());
  print("NODES_AFTER_PAIR=" + document.getElementById("nodesList").innerHTML);
})().catch(function(e) { print("ERR=" + e + " " + (e.stack || "")); });
"""


def _run_poll_scenario(tmp_path, scenario: str) -> dict[str, str]:
    gjs = shutil.which("gjs")
    if not gjs:
        pytest.skip("gjs is not installed")
    script = tmp_path / "cluster_poll.js"
    script.write_text(
        _DOM_STUB
        + "var __scenario = " + repr(scenario).replace("'", '"') + ";\n"
        + _FETCH_STUB
        + _page_script()
        + _POLL_SCENARIO
    )
    proc = subprocess.run([gjs, str(script)], capture_output=True, text=True, timeout=60)
    out: dict[str, str] = {}
    for line in proc.stdout.splitlines():
        if "=" in line and not line.startswith("ERR="):
            key, value = line.split("=", 1)
            out[key] = value
    assert "ERR=" not in proc.stdout, proc.stdout
    assert proc.returncode == 0, proc.stderr
    return out


def test_single_transient_poll_failure_keeps_paired_nodes(tmp_path):
    out = _run_poll_scenario(tmp_path, "transient")
    assert "rueckgrat-239" in out["AFTER_LOAD"]
    assert "rueckgrat-239" in out["AFTER_ONE_FAILURE"]
    assert "Failed to fetch" not in out["AFTER_ONE_FAILURE"]
    assert "rueckgrat-239" in out["AFTER_TWO_FAILURES"]
    assert "Failed to fetch" not in out["AFTER_TWO_FAILURES"]


def test_sustained_poll_failures_show_error(tmp_path):
    out = _run_poll_scenario(tmp_path, "sustained")
    assert "Failed to fetch" in out["AFTER_THREE_FAILURES"]


def test_successful_poll_after_failures_resets_counter(tmp_path):
    out = _run_poll_scenario(tmp_path, "recover")
    assert "rueckgrat-239" in out["AFTER_RECOVERY"]
    assert "Failed to fetch" not in out["AFTER_RECOVERY"]
    # two more failures after the successful poll are still below the threshold
    assert "rueckgrat-239" in out["AFTER_TWO_MORE_FAILURES"]
    assert "Failed to fetch" not in out["AFTER_TWO_MORE_FAILURES"]
    assert "rueckgrat-239-renamed" in out["AFTER_UPDATE"]


def test_manual_refresh_failure_shows_error(tmp_path):
    out = _run_poll_scenario(tmp_path, "manual")
    assert "Failed to fetch" in out["AFTER_MANUAL_FAILURE"]


def test_initial_load_failure_shows_error(tmp_path):
    out = _run_poll_scenario(tmp_path, "initial")
    assert "Failed to fetch" in out["AFTER_INITIAL_FAILURE"]


def test_overlapping_background_poll_is_skipped(tmp_path):
    out = _run_poll_scenario(tmp_path, "overlap")
    assert out["CALLS_WHILE_HELD"] == out["CALLS_BEFORE_SECOND"]


_POLL_SCENARIO = r"""
async function settle() { for (var i = 0; i < 60; i++) await Promise.resolve(); }
function nodesHtml() { return document.getElementById("nodesList").innerHTML; }
function nodeCalls() { return __calls.filter(function(c) { return c.indexOf("GET /api/cluster/nodes") === 0 && c.indexOf("/pair") < 0; }).length; }
(async function() {
  await settle();
  __nodes = [{ node_id: "n239", hostname: "rueckgrat-239", ip: "192.168.2.239", online: true, gpu_backend: "cpu", settings: {} }];
  if (__scenario === "initial") {
    __failNodes = true;
    await loadState();
    await settle();
    print("AFTER_INITIAL_FAILURE=" + nodesHtml());
    return;
  }
  await loadState();
  await settle();
  print("AFTER_LOAD=" + nodesHtml());
  if (__scenario === "transient" || __scenario === "sustained") {
    __failNodes = true;
    await loadState(true);
    await settle();
    print("AFTER_ONE_FAILURE=" + nodesHtml());
    await loadState(true);
    await settle();
    print("AFTER_TWO_FAILURES=" + nodesHtml());
    await loadState(true);
    await settle();
    print("AFTER_THREE_FAILURES=" + nodesHtml());
  } else if (__scenario === "recover") {
    __failNodes = true;
    await loadState(true);
    await loadState(true);
    await settle();
    __failNodes = false;
    await loadState(true);
    await settle();
    print("AFTER_RECOVERY=" + nodesHtml());
    __failNodes = true;
    await loadState(true);
    await loadState(true);
    await settle();
    print("AFTER_TWO_MORE_FAILURES=" + nodesHtml());
    __failNodes = false;
    __nodes = [{ node_id: "n239", hostname: "rueckgrat-239-renamed", ip: "192.168.2.239", online: true, gpu_backend: "cpu", settings: {} }];
    await loadState(true);
    await settle();
    print("AFTER_UPDATE=" + nodesHtml());
  } else if (__scenario === "manual") {
    __failNodes = true;
    await loadState();
    await settle();
    print("AFTER_MANUAL_FAILURE=" + nodesHtml());
  } else if (__scenario === "overlap") {
    __holdNodes = true;
    var first = loadState(true);
    await settle();
    print("CALLS_BEFORE_SECOND=" + nodeCalls());
    var second = loadState(true);
    await settle();
    print("CALLS_WHILE_HELD=" + nodeCalls());
    __holdNodes = false;
    __pendingNodes.forEach(function(r) { r(); });
    await first;
    await second;
    await settle();
  }
})().catch(function(e) { print("ERR=" + e + " " + (e.stack || "")); });
"""


# ---- auto-refresh after Apply & Deploy -----------------------------------------------------------

_DEPLOY_STUB = r"""
var __reloads = 0;
window.location.reload = function() { __reloads++; };
var __now = 1000000;
Date.now = function() { return __now; };
var __applyUpdated = [];
var __deployNodes = [];
var __deployFail = false;
var __fetchBeforeDeploy = fetch;
fetch = function(url, opts) {
  opts = opts || {};
  if (url.indexOf("/api/cluster/plan/apply") === 0) {
    __calls.push("POST " + url);
    return Promise.resolve({ ok: true, status: 200, text: function(){ return Promise.resolve(JSON.stringify({ updated_nodes: __applyUpdated, nodes: __deployNodes })); } });
  }
  if (url.indexOf("/api/cluster/nodes") === 0 && (opts.method || "GET") === "GET" && url.indexOf("/pair") < 0) {
    __calls.push("GET " + url);
    if (__deployFail) return Promise.reject(new TypeError("Failed to fetch"));
    var data = { nodes: __deployNodes, settings: { advanced: {} }, discovered_peers: [] };
    return Promise.resolve({ ok: true, status: 200, text: function(){ return Promise.resolve(JSON.stringify(data)); } });
  }
  return __fetchBeforeDeploy(url, opts);
};
async function settle() { for (var i = 0; i < 40; i++) await Promise.resolve(); }
async function clickApply() {
  var btn = document.getElementById("setupApplyBtn");
  for (var i = 0; i < (btn.listeners.click || []).length; i++) await btn.listeners.click[i]({});
  await settle();
}
async function poll() { await loadState(true); await settle(); }
function hubNode(applied, status, state) {
  return { node_id: "hub1", hostname: "hub", mode: "hub", roles: ["hub"], online: true, gpu_backend: "cpu", settings: {},
           desired_revision: "rev-5", applied_revision: applied, deploy_status: status, deploy: { state: state || "idle" } };
}
function workerNode(applied, status, state) {
  return { node_id: "w1", hostname: "worker", mode: "worker", roles: ["chat"], online: true, gpu_backend: "cpu", settings: {},
           desired_revision: "rev-3", applied_revision: applied, deploy_status: status, deploy: { state: state || "idle" } };
}
(async function() {
  await settle();
  await loadState();
  await settle();
  var s = __scenario;
  if (s === "nochange") {
    __applyUpdated = [];
    __deployNodes = [hubNode("rev-4", "Synced")];
    await clickApply();
    await poll();
    print("RELOADS=" + __reloads + " ARMED=" + (postDeployRefresh !== null));
    return;
  }
  if (s === "nopoll") {
    // deploy finished, but nothing was applied from this page: background polls never reload
    __deployNodes = [hubNode("rev-5", "Synced")];
    await poll();
    await poll();
    print("RELOADS=" + __reloads);
    return;
  }
  if (s === "worker") {
    __applyUpdated = [workerNode("rev-2", "Pending")];
    __deployNodes = [hubNode("rev-4", "Synced"), workerNode("rev-2", "Pending")];
    await clickApply();
    print("MSG=" + document.getElementById("setupMsg").textContent);
    await poll();
    print("RELOADS_PENDING=" + __reloads);
    __deployNodes = [hubNode("rev-4", "Synced"), workerNode("rev-2", "Building", "building")];
    await poll();
    print("RELOADS_BUILDING=" + __reloads);
    // hub not queued: reload as soon as the worker caught up
    __deployNodes = [hubNode("rev-4", "Synced"), workerNode("rev-3", "Synced")];
    await poll();
    print("RELOADS_DONE=" + __reloads + " ARMED=" + (postDeployRefresh !== null));
    await poll();
    print("RELOADS_AGAIN=" + __reloads);
    return;
  }
  if (s === "hubrestart") {
    __applyUpdated = [hubNode("rev-4", "Pending")];
    __deployNodes = [hubNode("rev-4", "Pending")];
    await clickApply();
    // hub reports the revision, then its container restarts and polls fail
    __deployNodes = [hubNode("rev-5", "Synced")];
    await poll();
    print("RELOADS_BEFORE_RESTART=" + __reloads);
    __deployFail = true;
    await poll();
    await poll();
    await poll();
    await poll();
    print("RELOADS_WHILE_DOWN=" + __reloads + " ARMED=" + (postDeployRefresh !== null));
    __deployFail = false;
    await poll();
    print("RELOADS_BACK=" + __reloads);
    return;
  }
  if (s === "hubsettle") {
    // hub queued but no failed poll seen: wait the settle time before reloading
    __applyUpdated = [hubNode("rev-4", "Pending")];
    __deployNodes = [hubNode("rev-5", "Synced")];
    await clickApply();
    await poll();
    print("RELOADS_EARLY=" + __reloads);
    __now += 16000;
    await poll();
    print("RELOADS_SETTLED=" + __reloads);
    return;
  }
  if (s === "failed" || s === "canceled") {
    __applyUpdated = [workerNode("rev-2", "Pending")];
    __deployNodes = [workerNode("rev-2", "Pending")];
    await clickApply();
    __deployNodes = [s === "failed" ? workerNode("rev-2", "Failed", "failed") : workerNode("rev-2", "Canceled", "canceled")];
    await poll();
    // even if the node later catches up, the stopped watch does not reload
    __deployNodes = [workerNode("rev-3", "Synced")];
    await poll();
    print("RELOADS=" + __reloads + " ARMED=" + (postDeployRefresh !== null));
    return;
  }
  if (s === "timeout") {
    __applyUpdated = [workerNode("rev-2", "Pending")];
    __deployNodes = [workerNode("rev-2", "Pending")];
    await clickApply();
    __now += 11 * 60 * 1000;
    await poll();
    print("ARMED_AFTER_TIMEOUT=" + (postDeployRefresh !== null));
    __deployNodes = [workerNode("rev-3", "Synced")];
    await poll();
    print("RELOADS=" + __reloads);
    return;
  }
})().catch(function(e) { print("ERR=" + e + " " + (e.stack || "")); });
"""


def _run_deploy_scenario(tmp_path, scenario: str) -> dict[str, str]:
    gjs = shutil.which("gjs")
    if not gjs:
        pytest.skip("gjs is not installed")
    script = tmp_path / "cluster_deploy.js"
    script.write_text(
        _DOM_STUB
        + "var __scenario = " + repr(scenario).replace("'", '"') + ";\n"
        + _FETCH_STUB
        + _page_script()
        + _DEPLOY_STUB
    )
    proc = subprocess.run([gjs, str(script)], capture_output=True, text=True, timeout=60)
    out: dict[str, str] = {}
    for line in proc.stdout.splitlines():
        if "=" not in line or line.startswith("ERR="):
            continue
        for part in re.split(r" (?=[A-Z_]+=)", line):
            key, value = part.split("=", 1)
            out[key] = value
    assert "ERR=" not in proc.stdout, proc.stdout
    assert proc.returncode == 0, proc.stderr
    return out


def test_no_refresh_without_apply_deploy(tmp_path):
    assert _run_deploy_scenario(tmp_path, "nopoll")["RELOADS"] == "0"


def test_apply_without_queued_nodes_does_not_arm_refresh(tmp_path):
    out = _run_deploy_scenario(tmp_path, "nochange")
    assert out["ARMED"] == "false"
    assert out["RELOADS"] == "0"


def test_refresh_once_when_queued_worker_deploy_finishes(tmp_path):
    out = _run_deploy_scenario(tmp_path, "worker")
    assert "refreshes automatically" in out["MSG"]
    assert out["RELOADS_PENDING"] == "0"
    assert out["RELOADS_BUILDING"] == "0"
    assert out["RELOADS_DONE"] == "1"
    assert out["ARMED"] == "false"
    assert out["RELOADS_AGAIN"] == "1"


def test_refresh_waits_for_hub_restart_and_survives_failed_polls(tmp_path):
    out = _run_deploy_scenario(tmp_path, "hubrestart")
    assert out["RELOADS_BEFORE_RESTART"] == "0"
    assert out["RELOADS_WHILE_DOWN"] == "0"
    assert out["ARMED"] == "true"
    assert out["RELOADS_BACK"] == "1"


def test_hub_deploy_without_observed_restart_reloads_after_settle(tmp_path):
    out = _run_deploy_scenario(tmp_path, "hubsettle")
    assert out["RELOADS_EARLY"] == "0"
    assert out["RELOADS_SETTLED"] == "1"


def test_deploy_failure_stops_waiting_without_reload(tmp_path):
    out = _run_deploy_scenario(tmp_path, "failed")
    assert out["RELOADS"] == "0"
    assert out["ARMED"] == "false"


def test_canceled_deploy_stops_waiting_without_reload(tmp_path):
    out = _run_deploy_scenario(tmp_path, "canceled")
    assert out["RELOADS"] == "0"
    assert out["ARMED"] == "false"


def test_refresh_watch_expires_after_timeout(tmp_path):
    out = _run_deploy_scenario(tmp_path, "timeout")
    assert out["ARMED_AFTER_TIMEOUT"] == "false"
    assert out["RELOADS"] == "0"
