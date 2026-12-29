#include "agent.h"

#include <iostream>
#include <thread>

namespace rueckgrat::agent {

Agent::Agent(Config config)
    : m_config(std::move(config)),
      m_identity(m_config.dataDir),
      m_state(m_config.dataDir / "state.json"),
      m_hardwareProbe(m_commandRunner, m_config.dataDir),
      m_pairingManager(m_state),
      m_stackManager(m_config.dataDir, m_commandRunner, &m_state),
      m_selfUpdater(m_config.binaryPath, m_commandRunner),
      m_hubClient(m_state, m_identity),
      m_discovery(m_state, m_identity, m_hardwareProbe, m_config.port),
      m_httpServer(m_state,
                   m_identity,
                   m_hardwareProbe,
                   m_discovery,
                   m_pairingManager,
                   m_stackManager,
                   m_commandRunner,
                   m_config.port) {}

Agent::~Agent() {
    stop();
}

bool Agent::start() {
    if (m_started.exchange(true)) {
        return true;
    }

    if (!m_identity.loadOrCreate()) {
        std::cerr << "[rueckgrat-agent] Failed to initialize node identity\n";
        m_started.store(false);
        return false;
    }

    m_stackManager.setAppliedRevisionCallback([this](const std::string& revision) {
        m_state.setAppliedRevision(revision);
        m_state.save();
    });

    m_state.load();
    if (m_state.getNodeId() != m_identity.getNodeId()) {
        m_state.setNodeId(m_identity.getNodeId());
        m_state.save();
    }

    if (m_state.getMode() == AgentState::Mode::Unpaired &&
        m_pairingManager.getPairingCode().empty()) {
        m_pairingManager.rotatePairingCode();
    }

    if (!m_httpServer.start()) {
        std::cerr << "[rueckgrat-agent] Failed to start HTTPS server on port "
                  << m_config.port << "\n";
        m_started.store(false);
        return false;
    }

    m_discovery.setHttpPort(m_httpServer.getBoundPort());
    if (!m_discovery.start()) {
        std::cerr << "[rueckgrat-agent] Warning: LAN multicast discovery could not start\n";
    }

    std::cout << "[rueckgrat-agent] Started v" << RUECKGRAT_AGENT_VERSION
              << " node_id=" << m_identity.getNodeId()
              << " mode=" << AgentState::modeToString(m_state.getMode())
              << " port=" << m_httpServer.getBoundPort() << "\n";

    if (m_state.getMode() == AgentState::Mode::Unpaired) {
        std::cout << "[rueckgrat-agent] Pairing code: " << m_pairingManager.getPairingCode()
                  << "\n";
    }

    return true;
}

void Agent::runLoop() {
    while (!m_stopRequested.load()) {
        if (m_state.getMode() != AgentState::Mode::Unpaired) {
            performHeartbeatTick();
        }

        // While a deploy runs, heartbeat faster so the Hub sees live phase and log updates.
        auto interval = m_config.heartbeatInterval;
        if (m_stackManager.isDeployActive() && interval > std::chrono::seconds(5)) {
            interval = std::chrono::seconds(5);
        }
        const auto deadline = std::chrono::steady_clock::now() + interval;
        while (!m_stopRequested.load() && std::chrono::steady_clock::now() < deadline) {
            std::this_thread::sleep_for(std::chrono::milliseconds(200));
        }
    }
}

void Agent::requestStop() {
    m_stopRequested.store(true);
}

void Agent::stop() {
    m_stopRequested.store(true);
    if (!m_started.exchange(false)) {
        return;
    }
    m_discovery.stop();
    m_httpServer.stop();
}

void Agent::performHeartbeatTick() {
    const auto hardware = m_hardwareProbe.probe();
    const auto containers = m_stackManager.getContainerStatuses();
    const auto response = m_hubClient.sendHeartbeat(
        hardware, containers, m_discovery.getPeers(), m_stackManager.getDeployProgress(), m_lastError);
    if (!response.ok) {
        m_pairingManager.recordHeartbeatFailure(response.httpStatus, response.certMismatch, response.error);
        std::cerr << "[rueckgrat-agent] Heartbeat failed: " << response.error << "\n";
        return;
    }
    m_pairingManager.recordHeartbeatSuccess();

    if (response.hubEndpoint.has_value()) {
        const auto& ep = *response.hubEndpoint;
        const bool changed = (ep.hubUrl != m_state.getHubUrl()
            || ep.hubCertFingerprint != m_state.getHubCertFingerprint());
        if (changed && ep.hubUrl.rfind("https://", 0) == 0 && ep.hubCertFingerprint.size() == 64) {
            if (m_hubClient.verifyPinnedHttpsEndpoint(ep.hubUrl, ep.hubCertFingerprint)) {
                m_state.setHubEndpoint(ep.hubUrl, ep.hubCertFingerprint);
                m_state.save();
                std::cout << "[rueckgrat-agent] Switched Hub endpoint to pinned HTTPS: " << ep.hubUrl << "\n";
            } else {
                std::cerr << "[rueckgrat-agent] Deferred Hub HTTPS switch (TLS verification failed for "
                          << ep.hubUrl << ")\n";
            }
        }
    }

    if (response.updateDirective.has_value()) {
        const auto updRes = m_selfUpdater.downloadAndApply(
            *response.updateDirective, RUECKGRAT_AGENT_VERSION, true);
        if (!updRes.ok) {
            m_lastError = "Self-update failed: " + updRes.error;
            std::cerr << "[rueckgrat-agent] " << m_lastError << "\n";
        } else {
            m_lastError.clear();
            if (updRes.updated) {
                requestStop();
                return;
            }
        }
    }

    for (const auto& cmd : response.containerCommands) {
        const auto controlRes = m_stackManager.controlContainer(cmd.service, cmd.action);
        if (!controlRes.ok) {
            std::cerr << "[rueckgrat-agent] Container " << cmd.action << " " << cmd.service
                      << " failed: " << controlRes.error << "\n";
        } else {
            std::cout << "[rueckgrat-agent] Container " << cmd.service << ": " << cmd.action << " done\n";
        }
    }

    if (response.cancelRevision > 0) {
        m_stackManager.cancel(response.cancelRevision);
    }

    if (response.desiredStack.has_value()) {
        const auto& stack = *response.desiredStack;
        if (!stack.revision.empty() && stack.revision != m_state.getAppliedRevision()) {
            // Apply on the deploy worker so heartbeats keep reporting progress during long builds.
            m_stackManager.requestApply(stack);
        }
    }
}

} // namespace rueckgrat::agent
