#pragma once

#include <atomic>
#include <chrono>
#include <cstdint>
#include <filesystem>
#include <memory>
#include <string>

#include "agent_state.h"
#include "command_runner.h"
#include "hardware_probe.h"
#include "http_server.h"
#include "hub_client.h"
#include "lan_discovery.h"
#include "node_identity.h"
#include "pairing_manager.h"
#include "self_updater.h"
#include "stack_manager.h"

namespace rueckgrat::agent {

class Agent {
public:
    struct Config {
        std::filesystem::path dataDir = "/var/lib/rueckgrat-agent";
        std::filesystem::path binaryPath = "/usr/local/bin/rueckgrat-agent";
        uint16_t port = 8443;
        std::chrono::seconds heartbeatInterval = std::chrono::seconds(10);
    };

    explicit Agent(Config config);
    ~Agent();

    bool start();
    void runLoop();
    void requestStop();
    void stop();

private:
    void performHeartbeatTick();

    Config m_config;
    std::atomic<bool> m_stopRequested{false};
    std::atomic<bool> m_started{false};
    std::string m_lastError;

    CommandRunner m_commandRunner;
    NodeIdentity m_identity;
    AgentState m_state;
    HardwareProbe m_hardwareProbe;
    PairingManager m_pairingManager;
    StackManager m_stackManager;
    SelfUpdater m_selfUpdater;
    HubClient m_hubClient;
    LanDiscovery m_discovery;
    HttpServer m_httpServer;
};

} // namespace rueckgrat::agent
