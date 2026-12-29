#pragma once

#include <optional>
#include <string>
#include <vector>

#include "agent_state.h"
#include "hardware_probe.h"
#include "lan_discovery.h"
#include "node_identity.h"
#include "self_updater.h"
#include "stack_manager.h"

namespace rueckgrat::agent {

class HubClient {
public:
    struct HubEndpoint {
        std::string hubUrl;
        std::string hubCertFingerprint;
    };

    struct ContainerCommand {
        std::string service;
        std::string action;  // "start" or "stop"
    };

    struct HeartbeatResponse {
        bool ok = false;
        int httpStatus = 0;
        std::string error;
        std::optional<StackManager::StackFiles> desiredStack;
        std::optional<SelfUpdater::UpdateDirective> updateDirective;
        std::optional<HubEndpoint> hubEndpoint;
        int cancelRevision = 0;
        std::vector<ContainerCommand> containerCommands;
        bool certMismatch = false;
    };

    HubClient(const AgentState& state, const NodeIdentity& identity);

    HeartbeatResponse sendHeartbeat(
        const HardwareProbe::Snapshot& hardware,
        const std::vector<StackManager::ContainerStatus>& containers,
        const std::vector<LanDiscovery::Peer>& discoveredPeers = {},
        const StackManager::DeployProgress& deploy = {},
        const std::string& lastError = {}) const;

    bool verifyPinnedHttpsEndpoint(const std::string& hubUrl, const std::string& expectedFingerprint) const;

    static HeartbeatResponse parseHeartbeatResponse(const std::string& body, int httpStatus);

private:
    struct ParsedUrl {
        bool valid = false;
        bool isHttps = true;
        std::string host;
        uint16_t port = 443;
        std::string basePath;
    };

    static ParsedUrl parseUrl(const std::string& url);
    static std::string toLowerHex(std::string value);

    HeartbeatResponse sendPinnedHttpsPost(const ParsedUrl& url,
                                          const std::string& path,
                                          const std::string& authToken,
                                          const std::string& expectedFingerprint,
                                          const std::string& jsonBody) const;

    const AgentState& m_state;
    const NodeIdentity& m_identity;
};

} // namespace rueckgrat::agent
