#include "http_server.h"

#include <algorithm>
#include <openssl/crypto.h>
#include <ctime>
#include <fstream>
#include <sstream>
#include <thread>

#include <nlohmann/json.hpp>

namespace rueckgrat::agent {

HttpServer::HttpServer(AgentState& state,
                       const NodeIdentity& identity,
                       const HardwareProbe& hardwareProbe,
                       const LanDiscovery& discovery,
                       PairingManager& pairingManager,
                       StackManager& stackManager,
                       const CommandRunner& commandRunner,
                       uint16_t port,
                       std::string bindAddress)
    : m_state(state),
      m_identity(identity),
      m_hardwareProbe(hardwareProbe),
      m_discovery(discovery),
      m_pairingManager(pairingManager),
      m_stackManager(stackManager),
      m_logCollector(stackManager.getStackDir(), commandRunner),
      m_sourcePacker(commandRunner),
      m_requestedPort(port),
      m_bindAddress(std::move(bindAddress)) {}

HttpServer::~HttpServer() {
    stop();
}

bool HttpServer::start() {
    if (m_running.exchange(true)) {
        return true;
    }

    m_server = std::make_unique<httplib::SSLServer>(
        m_identity.getCertPath().c_str(),
        m_identity.getKeyPath().c_str());

    if (!m_server->is_valid()) {
        m_server.reset();
        m_running.store(false);
        return false;
    }

    registerRoutes();

    if (m_requestedPort == 0) {
        const int port = m_server->bind_to_any_port(m_bindAddress);
        if (port <= 0) {
            m_server.reset();
            m_running.store(false);
            return false;
        }
        m_boundPort.store(static_cast<uint16_t>(port));
    } else {
        if (!m_server->bind_to_port(m_bindAddress, m_requestedPort)) {
            m_server.reset();
            m_running.store(false);
            return false;
        }
        m_boundPort.store(m_requestedPort);
    }

    m_thread = std::thread([this]() {
        m_server->listen_after_bind();
    });
    return true;
}

void HttpServer::stop() {
    m_bootstrapStop.store(true);
    std::lock_guard<std::mutex> threadLock(m_bootstrapThreadMutex);
    if (m_bootstrapThread.joinable()) {
        m_bootstrapThread.join();
    }

    if (!m_running.exchange(false)) {
        return;
    }

    if (m_server) {
        m_server->stop();
    }
    if (m_thread.joinable()) {
        m_thread.join();
    }
    m_server.reset();
    m_boundPort.store(0);
}

uint16_t HttpServer::getBoundPort() const {
    return m_boundPort.load();
}

void HttpServer::registerRoutes() {
    m_server->Get("/", [this](const httplib::Request&, httplib::Response& res) {
        // While the Hub is being built the node is already promoted, but the bootstrap page
        // must stay reachable so it can keep showing the live build progress.
        if (m_state.getMode() == AgentState::Mode::Unpaired || isBootstrapRunning()) {
            res.set_content(renderBootstrapHtml(), "text/html; charset=utf-8");
            return;
        }

        if (m_state.getMode() == AgentState::Mode::Worker && m_pairingManager.isOrphaned()) {
            res.set_content(renderOrphanedHtml(), "text/html; charset=utf-8");
            return;
        }

        std::string hubUrl = m_state.getHubUrl();
        while (!hubUrl.empty() && hubUrl.back() == '/') {
            hubUrl.pop_back();
        }
        // #330 the Hub's "/" opens the Cluster page until the cluster is installed and in sync, then the Dashboard
        const std::string suffix = "/cluster";
        if (hubUrl.size() >= suffix.size()
            && hubUrl.compare(hubUrl.size() - suffix.size(), suffix.size(), suffix) == 0) {
            hubUrl.resize(hubUrl.size() - suffix.size());
        }
        std::string location = hubUrl.empty() ? "/" : (hubUrl + "/");
        res.status = 302;
        res.set_header("Location", location);
    });

    m_server->Get("/api/info", [this](const httplib::Request&, httplib::Response& res) {
        const nlohmann::json info = {
            {"node_id", m_identity.getNodeId()},
            {"hostname", LanDiscovery::getLocalHostname()},
            {"agent_version", RUECKGRAT_AGENT_VERSION},
            {"mode", AgentState::modeToString(m_state.getMode())},
            {"cluster_id", m_state.getClusterId()},
            {"cluster_name", m_state.getClusterName()},
            {"orphaned", m_pairingManager.isOrphaned()},
            {"cert_fingerprint", m_identity.getCertFingerprint()},
            {"port", m_boundPort.load()},
            {"hardware", m_hardwareProbe.probe().toJson()}
        };
        res.set_content(info.dump(), "application/json");
    });

    m_server->Get("/api/peers", [this](const httplib::Request&, httplib::Response& res) {
        if (m_state.getMode() != AgentState::Mode::Unpaired) {
            res.status = 403;
            res.set_content(nlohmann::json{{"error", "Node is already paired"}}.dump(),
                            "application/json");
            return;
        }

        nlohmann::json peersJson = nlohmann::json::array();
        for (const auto& peer : m_discovery.getPeers()) {
            peersJson.push_back(peer.toJson());
        }

        nlohmann::json hubsJson = nlohmann::json::array();
        for (const auto& hub : m_discovery.getHubPeers()) {
            hubsJson.push_back(hub.toJson());
        }

        const nlohmann::json body = {
            {"peers", std::move(peersJson)},
            {"hubs", std::move(hubsJson)}
        };
        res.set_content(body.dump(), "application/json");
    });

    m_server->Post("/api/bootstrap/hub", [this](const httplib::Request& req, httplib::Response& res) {
        nlohmann::json body;
        try {
            body = nlohmann::json::parse(req.body);
        } catch (const std::exception&) {
            res.status = 400;
            res.set_content(nlohmann::json{{"error", "Invalid JSON"}}.dump(), "application/json");
            return;
        }

        const std::string clusterName = body.value("cluster_name", std::string{});
        const std::string source = body.value("source", std::string{});
        std::string hubUrl = body.value("hub_url", std::string{});
        if (hubUrl.empty()) {
            std::string host = extractRequestHost(req.get_header_value("Host"));
            if (host.empty()) {
                host = LanDiscovery::getLocalHostname();
            }
            hubUrl = "http://" + host + ":14223";
        }

        const auto promoteRes = m_pairingManager.promoteToHub(
            clusterName, hubUrl, m_identity.getCertFingerprint());
        if (!promoteRes.ok) {
            res.status = 400;
            res.set_content(nlohmann::json{{"error", promoteRes.error}}.dump(), "application/json");
            return;
        }

        const auto stackFiles = StackManager::buildDefaultHubStack(
            clusterName,
            source,
            m_state.getClusterId(),
            m_identity.getNodeId(),
            m_state.getAuthToken(),
            LanDiscovery::getLocalHostname(),
            m_state.getHubUrl());
        // Held across join + thread start so concurrent requests never join the same thread.
        std::lock_guard<std::mutex> threadLock(m_bootstrapThreadMutex);
        {
            std::lock_guard<std::mutex> lock(m_bootstrapMutex);
            if (m_bootstrapRunning) {
                res.status = 409;
                res.set_content(nlohmann::json{{"error", "Hub bootstrap is already running"}}.dump(),
                                "application/json");
                return;
            }
            m_bootstrapSecrets.clear();
            if (!m_state.getAuthToken().empty()) {
                m_bootstrapSecrets.push_back(m_state.getAuthToken());
            }
            m_bootstrapRunning = true;
        }

        // Build on the deploy worker so this request returns immediately and the page can
        // poll /api/bootstrap/status for live phase and build log updates.
        // The previous bootstrap thread has finished once m_bootstrapRunning is false.
        if (m_bootstrapThread.joinable()) {
            m_bootstrapThread.join();
        }
        m_bootstrapCancelRequested.store(false);
        m_stackManager.requestApply(stackFiles);
        m_bootstrapThread = std::thread(&HttpServer::finishBootstrap, this);

        const nlohmann::json okBody = {
            {"ok", true},
            {"started", true},
            {"cluster_id", m_state.getClusterId()},
            {"cluster_name", m_state.getClusterName()},
            {"hub_url", m_state.getHubUrl()}
        };
        res.status = 202;
        res.set_content(okBody.dump(), "application/json");
    });

    m_server->Get("/api/bootstrap/status", [this](const httplib::Request&, httplib::Response& res) {
        const auto progress = m_stackManager.getDeployProgress();
        const bool running = isBootstrapRunning();
        const std::string hubUrl = m_state.getHubUrl();
        const bool hubReady = progress.state == "done"
            && m_state.getMode() == AgentState::Mode::Hub && isHubReachable(hubUrl);

        nlohmann::json deploy = redactSecrets(progress.toJson());
        const int64_t now = static_cast<int64_t>(std::time(nullptr));
        deploy["elapsed_sec"] = progress.startedAt > 0 ? std::max<int64_t>(0, now - progress.startedAt) : 0;

        const nlohmann::json body = {
            {"mode", AgentState::modeToString(m_state.getMode())},
            {"bootstrap_running", running},
            {"hub_url", hubUrl},
            {"hub_ready", hubReady},
            {"deploy", std::move(deploy)}
        };
        res.set_content(body.dump(), "application/json");
    });

    m_server->Post("/api/bootstrap/cancel", [this](const httplib::Request& req, httplib::Response& res) {
        const bool bootstrapActive = isBootstrapRunning();
        if (!bootstrapActive && !isAuthorizedHubRequest(req)) {
            const bool paired = (m_state.getMode() != AgentState::Mode::Unpaired);
            res.status = 403;
            res.set_content(nlohmann::json{
                {"error", paired ? "Node is already paired; bootstrap is not running" : "Bootstrap is not running"}
            }.dump(), "application/json");
            return;
        }
        m_bootstrapCancelRequested.store(true);
        const bool canceled = m_stackManager.cancel(0);

        std::lock_guard<std::mutex> threadLock(m_bootstrapThreadMutex);
        if (m_bootstrapThread.joinable()) {
            m_bootstrapThread.join();
        }

        if (m_state.getMode() != AgentState::Mode::Unpaired) {
            m_state.resetToUnpaired();
            m_state.save();
            m_pairingManager.rotatePairingCode();
        }
        {
            std::lock_guard<std::mutex> lock(m_bootstrapMutex);
            m_bootstrapRunning = false;
        }

        const nlohmann::json okBody = {
            {"ok", true},
            {"canceled", canceled},
            {"mode", AgentState::modeToString(m_state.getMode())}
        };
        res.set_content(okBody.dump(), "application/json");
    });

    m_server->Post("/api/pair", [this](const httplib::Request& req, httplib::Response& res) {
        nlohmann::json body;
        try {
            body = nlohmann::json::parse(req.body);
        } catch (const std::exception&) {
            res.status = 400;
            res.set_content(nlohmann::json{{"error", "Invalid JSON"}}.dump(), "application/json");
            return;
        }

        PairingManager::PairRequest pairReq;
        pairReq.pairingCode = body.value("pairing_code", std::string{});
        pairReq.hubUrl = body.value("hub_url", std::string{});
        pairReq.hubCertFingerprint = body.value("hub_cert_fingerprint", std::string{});
        pairReq.authToken = body.value("auth_token", std::string{});
        pairReq.clusterId = body.value("cluster_id", std::string{});
        pairReq.clusterName = body.value("cluster_name", std::string{});

        const auto pairRes = m_pairingManager.pairWithHub(pairReq);
        if (!pairRes.ok) {
            if (pairRes.error == "Invalid pairing code") {
                res.status = 403;
            } else if (pairRes.error.rfind("Node is already ", 0) == 0) {
                res.status = 409;
            } else {
                res.status = 400;
            }
            res.set_content(nlohmann::json{{"error", pairRes.error}}.dump(), "application/json");
            return;
        }

        res.set_content(nlohmann::json{{"ok", true}}.dump(), "application/json");
    });

    m_server->Post("/api/unpair", [this](const httplib::Request&, httplib::Response& res) {
        const auto resetRes = m_pairingManager.resetOrphanedToUnpaired();
        if (!resetRes.ok) {
            res.status = (resetRes.error == "Node is not orphaned") ? 403 : 500;
            res.set_content(nlohmann::json{{"error", resetRes.error}}.dump(), "application/json");
            return;
        }
        res.set_content(nlohmann::json{
            {"ok", true},
            {"mode", AgentState::modeToString(m_state.getMode())}
        }.dump(), "application/json");
    });
    m_server->Get("/api/logs", [this](const httplib::Request& req, httplib::Response& res) {
        if (!isAuthorizedHubRequest(req)) {
            res.status = 401;
            res.set_header("WWW-Authenticate", "Bearer");
            res.set_content(nlohmann::json{{"error", "Unauthorized"}}.dump(), "application/json");
            return;
        }

        LogCollector::Query query;
        std::string error;
        if (!LogCollector::parseQuery(req.get_param_value("tail"),
                                      req.get_param_value("since"),
                                      req.get_param_value("service"),
                                      req.get_param_value("include_agent"),
                                      query,
                                      error)) {
            res.status = 400;
            res.set_content(nlohmann::json{{"error", error}}.dump(), "application/json");
            return;
        }

        const auto logs = m_logCollector.collect(query);
        nlohmann::json entries = nlohmann::json::array();
        for (const auto& entry : logs.entries) {
            entries.push_back({
                {"ts", entry.ts},
                {"service", entry.service},
                {"level", entry.level},
                {"line", entry.line}
            });
        }
        const nlohmann::json body = {
            {"node_id", m_identity.getNodeId()},
            {"entries", std::move(entries)},
            {"services", logs.services},
            {"warnings", logs.warnings}
        };
        res.set_content(body.dump(), "application/json");
    });

    m_server->Get("/api/source-tarball", [this](const httplib::Request& req, httplib::Response& res) {
        if (!isAuthorizedHubRequest(req)) {
            res.status = 401;
            res.set_header("WWW-Authenticate", "Bearer");
            res.set_content(nlohmann::json{{"error", "Unauthorized"}}.dump(), "application/json");
            return;
        }

        const std::string path = req.get_param_value("path");
        const auto packed = m_sourcePacker.pack(path);
        if (!packed.ok) {
            res.status = packed.httpStatus;
            res.set_content(nlohmann::json{{"error", packed.error}}.dump(), "application/json");
            return;
        }

        std::error_code ec;
        const auto fileSize = std::filesystem::file_size(packed.archivePath, ec);
        if (ec) {
            std::filesystem::remove(packed.archivePath, ec);
            res.status = 500;
            res.set_content(nlohmann::json{{"error", "Failed to stat packed source archive"}}.dump(), "application/json");
            return;
        }

        struct TempArchiveReader {
            std::filesystem::path path;
            std::ifstream stream;
            explicit TempArchiveReader(std::filesystem::path p)
                : path(std::move(p)), stream(path, std::ios::binary) {}
            ~TempArchiveReader() {
                if (stream.is_open()) {
                    stream.close();
                }
                std::error_code removeEc;
                std::filesystem::remove(path, removeEc);
            }
        };

        auto reader = std::make_shared<TempArchiveReader>(packed.archivePath);
        if (!reader->stream.is_open()) {
            res.status = 500;
            res.set_content(nlohmann::json{{"error", "Failed to open packed source archive"}}.dump(), "application/json");
            return;
        }

        res.status = 200;
        res.set_header("Content-Disposition", "attachment; filename=\"rueckgrat-local.tar.gz\"");
        res.set_content_provider(
            static_cast<size_t>(fileSize),
            "application/gzip",
            [reader](size_t offset, size_t length, httplib::DataSink& sink) {
                reader->stream.clear();
                reader->stream.seekg(static_cast<std::streamoff>(offset));
                std::vector<char> buf(std::min<size_t>(length, 65536));
                size_t remaining = length;
                while (remaining > 0) {
                    const size_t toRead = std::min(remaining, buf.size());
                    reader->stream.read(buf.data(), static_cast<std::streamsize>(toRead));
                    const auto got = static_cast<size_t>(reader->stream.gcount());
                    if (got == 0) {
                        return false;
                    }
                    if (!sink.write(buf.data(), got)) {
                        return false;
                    }
                    remaining -= got;
                }
                return true;
            });
    });
}

std::string HttpServer::extractRequestHost(const std::string& hostHeader) {
    if (hostHeader.empty()) {
        return {};
    }
    if (hostHeader.front() == '[') {
        const auto close = hostHeader.find(']');
        if (close != std::string::npos) {
            return hostHeader.substr(0, close + 1);
        }
        return hostHeader;
    }
    const auto colon = hostHeader.find(':');
    if (colon != std::string::npos) {
        return hostHeader.substr(0, colon);
    }
    return hostHeader;
}

std::string HttpServer::renderBootstrapHtml() const {
    const std::string code = m_pairingManager.getPairingCode();
    const std::string host = LanDiscovery::getLocalHostname();

    std::ostringstream html;
    html << "<!doctype html>\n"
         << "<html lang=\"en\"><head><meta charset=\"utf-8\">"
         << "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
         << "<title>R&uuml;ckgrat Agent Bootstrap</title>"
         << "<style>"
         << "body{font-family:system-ui,sans-serif;max-width:680px;margin:2rem auto;padding:0 1rem;background:#111;color:#eee}"
         << "section{background:#1b1b1b;border:1px solid #2e2e2e;border-radius:8px;padding:1.25rem;margin:1rem 0}"
         << "h1,h2{margin-top:0}input,button{font-size:1rem;padding:.5rem .75rem;border-radius:6px;border:1px solid #444;background:#222;color:#eee}"
         << "button{background:#2d6cdf;border-color:#2d6cdf;cursor:pointer}button:hover{background:#2357b8}"
         << "button:disabled{opacity:.5;cursor:default}"
         << ".code{font-size:2rem;letter-spacing:.3rem;font-weight:700;font-family:monospace;padding:.5rem 1rem;background:#0b0b0b;display:inline-block;border-radius:6px}"
         << ".muted{color:#aaa;font-size:.9rem}ul{padding-left:1.2rem}"
         << ".deploy-strip{margin:1rem 0 0;font-size:.9rem}"
         << ".deploy-head{display:flex;align-items:baseline;gap:.5rem;flex-wrap:wrap}"
         << "button.secondary{background:#2b2b2b;border-color:#444}button.secondary:hover{background:#3a3a3a}"
         << ".deploy-phase{font-weight:600}.deploy-strip.failed .deploy-phase{color:#e5534b}.deploy-strip.canceled .deploy-phase{color:#f59e0b}"
         << ".deploy-bar{position:relative;height:4px;margin-top:.35rem;background:#2e2e2e;border-radius:2px;overflow:hidden}"
         << ".deploy-bar>span{position:absolute;top:0;bottom:0;width:35%;border-radius:2px;background:#2d6cdf;animation:deploy-slide 1.4s ease-in-out infinite}"
         << ".deploy-bar.determinate>span{left:0;width:0;animation:none;transition:width .4s ease}"
         << ".deploy-strip.done .deploy-bar>span{animation:none;left:0;width:100%;background:#3fb950}"
         << ".deploy-strip.failed .deploy-bar>span{animation:none;left:0;width:100%;background:#e5534b}"
         << ".deploy-strip.canceled .deploy-bar>span{animation:none;left:0;width:100%;background:#f59e0b}"
         << "@keyframes deploy-slide{0%{left:-35%}100%{left:100%}}"
         << ".deploy-strip details{margin-top:.35rem}summary{cursor:pointer;color:#aaa;font-size:.88rem}"
         << "pre.deploy-log{background:#0b0b0b;border:1px solid #2e2e2e;border-radius:6px;padding:.5rem .6rem;margin:.35rem 0 0;"
         << "max-height:320px;overflow:auto;font-size:.8rem;white-space:pre-wrap;word-break:break-word}"
         << ".deploy-actions{margin:.75rem 0 0;display:flex;gap:.5rem;align-items:center}"
         << ".deploy-actions a,#hubList a{color:#6ea8ff}"
         << "</style></head><body>"
         << "<h1>R&uuml;ckgrat Node Bootstrap</h1>"
         << "<p class=\"muted\">Host: <strong>" << host << "</strong> &middot; Node ID: <code>"
         << m_identity.getNodeId() << "</code></p>"
         << "<section><h2>Start a new Hub here</h2>"
         << "<p class=\"muted\">Promote this machine to run a new R&uuml;ckgrat Hub cluster.</p>"
         << "<form id=\"hubForm\">"
         << "<p><input id=\"clusterName\" placeholder=\"Cluster name (e.g. production)\" value=\"production\" required></p>"
         << "<details style=\"margin:0 0 1rem\"><summary>Advanced</summary>"
         << "<p><input id=\"source\" style=\"width:100%;box-sizing:border-box\" value=\""
         << StackManager::kDefaultSourceUrl << "\" placeholder=\"Source\"></p>"
         << "<p class=\"muted\">Source: a GitHub tarball URL (.tar.gz) or a local checkout path like /home/martin/dev/Rueckgrat. The Hub image is built locally from it.</p>"
         << "</details>"
         << "<button type=\"submit\" id=\"hubStart\">Start Hub</button>"
         << "</form><p id=\"hubStatus\" class=\"muted\"></p>"
         << "<div id=\"deployStrip\" class=\"deploy-strip\" style=\"display:none\">"
         << "<div class=\"deploy-head\"><span id=\"deployPhase\" class=\"deploy-phase\"></span>"
         << "<span id=\"deployElapsed\" class=\"muted\"></span>"
         << "<span id=\"deployMessage\" class=\"muted\"></span></div>"
         << "<div class=\"deploy-bar\" id=\"deployBar\"><span></span></div>"
         << "<details id=\"deployLogBox\" open><summary>Build log"
         << "<button type=\"button\" id=\"hubLogCopy\" class=\"secondary\" "
            "style=\"padding:.1rem .45rem;font-size:.76rem;margin-left:.5rem;vertical-align:middle\">Copy</button></summary>"
         << "<pre id=\"hubLog\" class=\"deploy-log\"></pre></details>"
         << "<p id=\"deployError\" class=\"muted\" style=\"display:none;color:#e5534b;white-space:pre-wrap\"></p>"
         << "<div class=\"deploy-actions\">"
         << "<a id=\"hubOpen\" href=\"#\" style=\"display:none\">Open Hub &rarr;</a>"
         << "<button type=\"button\" id=\"hubCancel\" class=\"secondary\" style=\"display:none\">Cancel</button>"
         << "<button type=\"button\" id=\"hubRetry\" style=\"display:none\">Retry</button>"
         << "</div></div>"
         << "</section>"
         << "<section><h2>Join an existing Hub</h2>"
         << "<p class=\"muted\">Approve this node in your Hub UI using the 6-digit pairing code:</p>"
         << "<div class=\"code\">" << code << "</div>"
         << "<h3>Discovered Hubs on LAN</h3><ul id=\"hubList\"><li class=\"muted\">Scanning...</li></ul>"
         << "<p class=\"muted\">Manual Hub URL fallback: <input id=\"manualHub\" placeholder=\"http://hub-ip:14223\"></p>"
         << "</section>"
         << "<script>"
         << "async function loadPeers(){try{const r=await fetch('/api/peers');if(!r.ok)return;"
         << "const d=await r.json();const ul=document.getElementById('hubList');ul.innerHTML='';"
         << "if(!d.hubs.length){ul.innerHTML='<li class=\"muted\">No Hubs detected yet</li>';return;}"
         << "for(const h of d.hubs){const li=document.createElement('li');const a=document.createElement('a');"
         << "let base=(typeof h.hub_url==='string'&&/^https?:\\/\\//i.test(h.hub_url))?h.hub_url:'http://'+h.ip+':14223';"
         << "base=base.replace(/\\/+$/,'');a.href=base+'/';"
         << "a.target='_blank';a.rel='noopener';"
         << "a.textContent=(h.cluster_name||h.hostname||'unnamed')+' ('+h.ip+':'+h.port+') \\u2014 Open Hub \\u2192';"
         << "li.appendChild(a);ul.appendChild(li);}"
         << "}catch(e){}}loadPeers();setInterval(loadPeers,5000);"
         << "const PHASES={queued:'Queued',downloading:'Downloading source',extracting:'Extracting',"
         << "downloading_models:'Downloading models',building:'Building images',starting:'Starting containers',"
         << "done:'Running',failed:'Failed',canceled:'Canceled'};"
         << "const ACTIVE=['queued','downloading','extracting','downloading_models','building','starting'];"
         << "const strip=document.getElementById('deployStrip');const logEl=document.getElementById('hubLog');"
         << "const startBtn=document.getElementById('hubStart');const retryBtn=document.getElementById('hubRetry');"
         << "const cancelBtn=document.getElementById('hubCancel');"
         << "const openLink=document.getElementById('hubOpen');const errEl=document.getElementById('deployError');"
         << "const hubStatus=document.getElementById('hubStatus');"
         << "let pollTimer=null;let startedLocally=false;let elapsedBase=0;let elapsedAt=0;let hubUrl='';"
         << "function fmtElapsed(s){s=Math.max(0,Math.floor(s));const m=Math.floor(s/60);const sec=s%60;"
         << "if(m>=60)return Math.floor(m/60)+'h '+(m%60)+'m';return m>0?(m+'m '+String(sec).padStart(2,'0')+'s'):(sec+'s');}"
         << "function hubLink(u){return (u||'').replace(/\\/+$/,'')+'/';}"
         << "function renderDeploy(st){const d=st.deploy||{};const state=d.state||'idle';"
         << "if(state==='idle'&&!startedLocally){return;}"
         << "strip.style.display='block';const active=ACTIVE.indexOf(state)>=0||(startedLocally&&state==='idle');"
         << "strip.classList.toggle('failed',state==='failed');strip.classList.toggle('done',state==='done');"
         << "strip.classList.toggle('canceled',state==='canceled');"
         << "document.getElementById('deployPhase').textContent=PHASES[state]||(startedLocally?'Queued':state);"
         << "if(typeof d.elapsed_sec==='number'){elapsedBase=d.elapsed_sec;elapsedAt=Date.now();}"
         << "const msg=document.getElementById('deployMessage');msg.textContent=d.message?('\\u00b7 '+d.message):'';"
         << "const bar=document.getElementById('deployBar');const pct=Number(d.progress_pct);"
         << "const known=ACTIVE.indexOf(state)>=0&&Number(d.progress_total_bytes)>0&&typeof d.progress_pct==='number'&&isFinite(pct)&&pct>=0;"
         << "bar.classList.toggle('determinate',known);bar.firstElementChild.style.width=known?(Math.max(0,Math.min(100,pct)).toFixed(1)+'%'):'';"
         << "const lines=Array.isArray(d.log_tail)?d.log_tail.slice():[];"
         << "if(state==='failed'&&d.error){String(d.error).split('\\n').forEach(l=>{if(l&&lines.indexOf(l)<0)lines.push(l);});}"
         << "const stick=logEl.scrollHeight-logEl.scrollTop-logEl.clientHeight<8;const prevTop=logEl.scrollTop;"
         << "const text=lines.join('\\n');if(logEl.textContent!==text){logEl.textContent=text;logEl.scrollTop=stick?logEl.scrollHeight:prevTop;}"
         << "errEl.style.display=(state==='failed'&&d.error)?'block':'none';errEl.textContent=state==='failed'?(d.error||''):'';"
         << "startBtn.disabled=active;cancelBtn.style.display=active?'inline-block':'none';"
         << "if(!active){cancelBtn.disabled=false;cancelBtn.textContent='Cancel';}"
         << "retryBtn.style.display=(state==='failed'||state==='canceled')?'inline-block':'none';"
         << "hubUrl=st.hub_url||hubUrl;const showOpen=state==='done'&&st.hub_ready;"
         << "openLink.style.display=showOpen?'inline':'none';openLink.href=hubLink(hubUrl);"
         << "if(state==='done'){hubStatus.textContent=st.hub_ready?'Hub is running.':'Hub containers started, waiting for the Hub to respond...';}"
         << "else if(state==='failed'){hubStatus.textContent='Hub setup failed.';}"
         << "else if(state==='canceled'){hubStatus.textContent='Hub setup canceled.';}"
         << "else if(active){hubStatus.textContent='Starting Hub (building locally, this can take a while)...';}"
         << "const stopped=state==='failed'||state==='canceled';"
         << "if(stopped&&pollTimer){clearInterval(pollTimer);pollTimer=null;startedLocally=false;}}"
         << "function tickElapsed(){const el=document.getElementById('deployElapsed');"
         << "if(!elapsedAt||strip.style.display==='none'){el.textContent='';return;}"
         << "const running=!strip.classList.contains('done')&&!strip.classList.contains('failed')&&!strip.classList.contains('canceled');"
         << "const s=elapsedBase+(running?(Date.now()-elapsedAt)/1000:0);el.textContent='\\u00b7 '+fmtElapsed(s);}"
         << "setInterval(tickElapsed,1000);"
         << "async function pollStatus(){try{const r=await fetch('/api/bootstrap/status');if(!r.ok)return;renderDeploy(await r.json());}catch(e){}}"
         << "function startPolling(){if(!pollTimer){pollTimer=setInterval(pollStatus,1500);}pollStatus();}"
         << "async function startHub(){hubStatus.textContent='Starting Hub (building locally, this can take a while)...';"
         << "errEl.style.display='none';retryBtn.style.display='none';openLink.style.display='none';startedLocally=true;"
         << "strip.classList.remove('failed','done','canceled');elapsedAt=0;"
         << "try{const r=await fetch('/api/bootstrap/hub',{method:'POST',headers:{'Content-Type':'application/json'},"
         << "body:JSON.stringify({cluster_name:document.getElementById('clusterName').value,source:document.getElementById('source').value.trim()})});"
         << "const d=await r.json();if(r.ok){hubUrl=d.hub_url||'';startPolling();}"
         << "else{startedLocally=false;hubStatus.textContent='Error: '+(d.error||'failed').split('\\n')[0];if(r.status===409){startPolling();}}}"
         << "catch(err){startedLocally=false;hubStatus.textContent='Error: '+err;}}"
         << "async function cancelHub(){cancelBtn.disabled=true;cancelBtn.textContent='Canceling...';"
         << "hubStatus.textContent='Canceling Hub setup...';"
         << "try{const r=await fetch('/api/bootstrap/cancel',{method:'POST'});"
         << "if(r.ok){await pollStatus();}else{cancelBtn.disabled=false;cancelBtn.textContent='Cancel';}}"
         << "catch(err){cancelBtn.disabled=false;cancelBtn.textContent='Cancel';hubStatus.textContent='Cancel failed: '+err;}}"
         << "document.getElementById('hubForm').addEventListener('submit',e=>{e.preventDefault();startHub();});"
         // Copy the build log; navigator.clipboard needs a secure context, plain http on the LAN falls back to execCommand
         << "async function copyToClipboard(text){if(navigator.clipboard&&window.isSecureContext){try{await navigator.clipboard.writeText(text);return true;}catch(_){}}"
         << "const ta=document.createElement('textarea');ta.value=text;ta.setAttribute('readonly','');ta.style.position='fixed';ta.style.opacity='0';"
         << "document.body.appendChild(ta);ta.select();let ok=false;try{ok=document.execCommand('copy');}catch(_){}ta.remove();return ok;}"
         << "document.getElementById('hubLogCopy').addEventListener('click',async e=>{e.preventDefault();e.stopPropagation();"
         << "const b=e.currentTarget;b.textContent=(await copyToClipboard(logEl.textContent))?'Copied':'Copy failed';"
         << "clearTimeout(b._copyTimer);b._copyTimer=setTimeout(()=>{b.textContent='Copy';},1200);});"
         << "retryBtn.addEventListener('click',()=>{startHub();});"
         << "cancelBtn.addEventListener('click',()=>{cancelHub();});"
         << "(async()=>{try{const r=await fetch('/api/bootstrap/status');if(!r.ok)return;const st=await r.json();"
         << "const state=(st.deploy||{}).state||'idle';"
         << "if(st.bootstrap_running||state==='failed'||state==='canceled'||state==='done'){startedLocally=true;renderDeploy(st);if(st.bootstrap_running||(state==='done'&&!st.hub_ready)){startPolling();}}"
         << "}catch(e){}})();"
         << "</script></body></html>";
    return html.str();
}


std::string HttpServer::escapeHtml(const std::string& input) {
    std::string out;
    out.reserve(input.size());
    for (char c : input) {
        switch (c) {
            case '&': out += "&amp;"; break;
            case '<': out += "&lt;"; break;
            case '>': out += "&gt;"; break;
            case '"': out += "&quot;"; break;
            case '\'': out += "&#39;"; break;
            default: out.push_back(c); break;
        }
    }
    return out;
}

std::string HttpServer::renderOrphanedHtml() const {
    const std::string host = escapeHtml(LanDiscovery::getLocalHostname());
    const std::string nodeId = escapeHtml(m_identity.getNodeId());
    const std::string clusterName = escapeHtml(m_state.getClusterName());
    const std::string hubUrl = escapeHtml(m_state.getHubUrl());
    const auto status = m_pairingManager.getOrphanStatus();
    const std::string reason = escapeHtml(status.reason);

    std::ostringstream html;
    html << "<!doctype html>\n"
         << "<html lang=\"en\"><head><meta charset=\"utf-8\">"
         << "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
         << "<title>R&uuml;ckgrat Node Disconnected</title>"
         << "<style>"
         << "body{font-family:system-ui,sans-serif;max-width:680px;margin:2rem auto;padding:0 1rem;background:#111;color:#eee}"
         << "section{background:#1b1b1b;border:1px solid #2e2e2e;border-radius:8px;padding:1.25rem;margin:1rem 0}"
         << "h1,h2{margin-top:0}button{font-size:1rem;padding:.5rem .85rem;border-radius:6px;border:1px solid #2d6cdf;background:#2d6cdf;color:#eee;cursor:pointer}"
         << "button:hover{background:#2357b8}button:disabled{opacity:.5;cursor:default}"
         << ".muted{color:#aaa;font-size:.9rem}.warn{color:#f59e0b}"
         << "</style></head><body>"
         << "<h1>R&uuml;ckgrat Node Disconnected</h1>"
         << "<p class=\"muted\">Host: <strong>" << host << "</strong> &middot; Node ID: <code>"
         << nodeId << "</code></p>"
         << "<section><h2>Previous Hub Unreachable or Rejecting</h2>"
         << "<p>This worker node was paired to cluster <strong>"
         << (clusterName.empty() ? std::string("unknown") : clusterName) << "</strong>"
         << (hubUrl.empty() ? std::string{} : (" (<code>" + hubUrl + "</code>)")) << ".</p>"
         << (reason.empty() ? std::string{} : ("<p class=\"warn\">" + reason + "</p>"))
         << "<p class=\"muted\">You can reconnect this node directly from your new Hub&rsquo;s Cluster page "
         << "(<strong>Search for existing nodes</strong> &rarr; <strong>Reconnect</strong>), "
         << "or reset it to unpaired here to get a fresh 6-digit pairing code.</p>"
         << "<button type=\"button\" id=\"unpairBtn\">Reset to unpaired</button>"
         << "<p id=\"unpairMsg\" class=\"muted\"></p>"
         << "</section>"
         << "<script>"
         << "const btn=document.getElementById('unpairBtn');"
         << "const msg=document.getElementById('unpairMsg');"
         << "btn.addEventListener('click',async()=>{"
         << "if(!confirm('Reset this node to unpaired so it can be paired with a new Hub?'))return;"
         << "btn.disabled=true;msg.textContent='Resetting...';"
         << "try{const r=await fetch('/api/unpair',{method:'POST'});const d=await r.json();"
         << "if(r.ok){location.reload();}else{msg.textContent='Error: '+(d.error||r.status);btn.disabled=false;}"
         << "}catch(e){msg.textContent='Error: '+e;btn.disabled=false;}"
         << "});"
         << "</script></body></html>";
    return html.str();
}

bool HttpServer::isBootstrapRunning() const {
    std::lock_guard<std::mutex> lock(m_bootstrapMutex);
    return m_bootstrapRunning;
}

void HttpServer::finishBootstrap() {
    while (!m_bootstrapStop.load() && m_stackManager.isDeployActive()) {
        std::this_thread::sleep_for(std::chrono::milliseconds(250));
    }
    if (m_bootstrapStop.load()) {
        return;
    }

    if (!m_bootstrapCancelRequested.load() && m_stackManager.getDeployProgress().state == "done") {
        // Keep serving the bootstrap page until the Hub answers, so it can offer the link.
        while (!m_bootstrapStop.load() && !m_bootstrapCancelRequested.load()
               && !isHubReachable(m_state.getHubUrl())) {
            std::this_thread::sleep_for(std::chrono::milliseconds(500));
        }
        if (m_bootstrapStop.load()) {
            return;
        }
    }
    if (m_bootstrapCancelRequested.load() || m_stackManager.getDeployProgress().state != "done") {
        m_state.resetToUnpaired();
        m_state.save();
        m_pairingManager.rotatePairingCode();
    }

    std::lock_guard<std::mutex> lock(m_bootstrapMutex);
    m_bootstrapRunning = false;
}

nlohmann::json HttpServer::redactSecrets(nlohmann::json deploy) const {
    std::vector<std::string> secrets;
    {
        std::lock_guard<std::mutex> lock(m_bootstrapMutex);
        secrets = m_bootstrapSecrets;
    }
    const std::string token = m_state.getAuthToken();
    if (!token.empty()) {
        secrets.push_back(token);
    }

    auto redact = [&secrets](std::string& text) {
        for (const auto& secret : secrets) {
            if (secret.size() < 8) {
                continue;
            }
            for (size_t pos = text.find(secret); pos != std::string::npos; pos = text.find(secret, pos + 3)) {
                text.replace(pos, secret.size(), "***");
            }
        }
    };

    for (const char* key : {"message", "error"}) {
        if (deploy.contains(key) && deploy[key].is_string()) {
            auto text = deploy[key].get<std::string>();
            redact(text);
            deploy[key] = text;
        }
    }
    if (deploy.contains("log_tail") && deploy["log_tail"].is_array()) {
        for (auto& line : deploy["log_tail"]) {
            if (line.is_string()) {
                auto text = line.get<std::string>();
                redact(text);
                line = text;
            }
        }
    }
    return deploy;
}

bool HttpServer::isHubReachable(const std::string& hubUrl) {
    return waitForHubReady(hubUrl, std::chrono::seconds(1));
}

bool HttpServer::waitForHubReady(const std::string& hubUrl, std::chrono::seconds timeout) {
    if (hubUrl.empty()) {
        return false;
    }
    const auto schemePos = hubUrl.find("://");
    if (schemePos == std::string::npos) {
        return false;
    }
    const auto pathPos = hubUrl.find('/', schemePos + 3);
    const std::string base = (pathPos == std::string::npos) ? hubUrl : hubUrl.substr(0, pathPos);

    const auto deadline = std::chrono::steady_clock::now() + timeout;
    while (std::chrono::steady_clock::now() < deadline) {
        httplib::Client client(base);
        client.set_connection_timeout(1, 0);
        client.set_read_timeout(2, 0);
        if (const auto res = client.Get("/cluster")) {
            if (res->status >= 200 && res->status < 500) {
                return true;
            }
        }
        std::this_thread::sleep_for(std::chrono::milliseconds(500));
    }
    return false;
}


bool HttpServer::isAuthorizedHubRequest(const httplib::Request& req) const {
    if (m_state.getMode() == AgentState::Mode::Unpaired) {
        return false;
    }
    const std::string token = m_state.getAuthToken();
    if (token.empty()) {
        return false;
    }
    const std::string header = req.get_header_value("Authorization");
    const std::string prefix = "Bearer ";
    if (header.size() <= prefix.size() || header.compare(0, prefix.size(), prefix) != 0) {
        return false;
    }
    const std::string presented = header.substr(prefix.size());
    if (presented.size() != token.size()) {
        return false;
    }
    return CRYPTO_memcmp(presented.data(), token.data(), token.size()) == 0;
}

} // namespace rueckgrat::agent
