#pragma once

#include <atomic>
#include <chrono>
#include <cstdint>
#include <memory>
#include <mutex>
#include <string>
#include <vector>
#include <thread>

#include <httplib.h>

#include "agent_state.h"
#include "hardware_probe.h"
#include "lan_discovery.h"
#include "log_collector.h"
#include "node_identity.h"
#include "pairing_manager.h"
#include "source_packer.h"
#include "stack_manager.h"

namespace rueckgrat::agent {

class HttpServer {
public:
    HttpServer(AgentState& state,
               const NodeIdentity& identity,
               const HardwareProbe& hardwareProbe,
               const LanDiscovery& discovery,
               PairingManager& pairingManager,
               StackManager& stackManager,
               const CommandRunner& commandRunner,
               uint16_t port = 8443,
               std::string bindAddress = "0.0.0.0");

    ~HttpServer();

    bool start();
    void stop();

    uint16_t getBoundPort() const;

private:
    void registerRoutes();
    std::string renderBootstrapHtml() const;
    std::string renderOrphanedHtml() const;
    static std::string escapeHtml(const std::string& input);
    static bool waitForHubReady(const std::string& hubUrl, std::chrono::seconds timeout);
    static std::string extractRequestHost(const std::string& hostHeader);
    static bool isHubReachable(const std::string& hubUrl);
    bool isBootstrapRunning() const;
    // Waits for the background bootstrap deploy to finish; on failure returns the node to
    // unpaired so the bootstrap page can be retried.
    void finishBootstrap();
    nlohmann::json redactSecrets(nlohmann::json deploy) const;
    // True when the request carries the bearer token the Hub assigned at pairing.
    bool isAuthorizedHubRequest(const httplib::Request& req) const;

    AgentState& m_state;
    const NodeIdentity& m_identity;
    const HardwareProbe& m_hardwareProbe;
    const LanDiscovery& m_discovery;
    PairingManager& m_pairingManager;
    StackManager& m_stackManager;
    LogCollector m_logCollector;
    SourcePacker m_sourcePacker;

    uint16_t m_requestedPort;
    std::atomic<uint16_t> m_boundPort{0};
    std::string m_bindAddress;

    std::unique_ptr<httplib::SSLServer> m_server;
    std::thread m_thread;
    std::atomic<bool> m_running{false};

    mutable std::mutex m_bootstrapMutex;
    bool m_bootstrapRunning = false;
    std::atomic<bool> m_bootstrapStop{false};
    std::atomic<bool> m_bootstrapCancelRequested{false};
    std::thread m_bootstrapThread;
    std::mutex m_bootstrapThreadMutex;
    // Secrets of the current/last bootstrap, masked in status responses.
    std::vector<std::string> m_bootstrapSecrets;
};

} // namespace rueckgrat::agent
