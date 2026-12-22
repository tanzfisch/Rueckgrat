#pragma once

#include <atomic>
#include <chrono>
#include <cstdint>
#include <map>
#include <mutex>
#include <string>
#include <thread>
#include <vector>

#include <nlohmann/json.hpp>

#include "agent_state.h"
#include "hardware_probe.h"
#include "node_identity.h"

namespace rueckgrat::agent {

class LanDiscovery {
public:
    static constexpr const char* kDefaultMulticastGroup = "239.255.77.88";
    static constexpr uint16_t kDefaultMulticastPort = 47788;

    struct Peer {
        std::string nodeId;
        std::string hostname;
        std::string ip;
        uint16_t port = 0;
        AgentState::Mode mode = AgentState::Mode::Unpaired;
        std::string clusterId;
        std::string clusterName;
        std::string certFingerprint;
        std::string hubUrl;
        HardwareProbe::Snapshot hardware;
        std::chrono::steady_clock::time_point lastSeen;

        nlohmann::json toJson() const;
    };

    LanDiscovery(const AgentState& state,
                 const NodeIdentity& identity,
                 const HardwareProbe& hardwareProbe,
                 uint16_t httpPort,
                 std::string multicastGroup = kDefaultMulticastGroup,
                 uint16_t multicastPort = kDefaultMulticastPort,
                 std::chrono::seconds peerTtl = std::chrono::seconds(30),
                 std::chrono::seconds beaconInterval = std::chrono::seconds(5));

    ~LanDiscovery();

    bool start();
    void stop();

    void setHttpPort(uint16_t httpPort);

    nlohmann::json buildBeaconJson() const;
    bool ingestBeacon(const std::string& payload,
                      const std::string& senderIp,
                      std::chrono::steady_clock::time_point now = std::chrono::steady_clock::now());
    void pruneExpired(std::chrono::steady_clock::time_point now = std::chrono::steady_clock::now());

    std::vector<Peer> getPeers() const;
    std::vector<Peer> getHubPeers() const;

    static std::string getLocalHostname();

private:
    void listenLoop();
    void broadcastLoop();
    void sendBeaconOnce() const;

    const AgentState& m_state;
    const NodeIdentity& m_identity;
    const HardwareProbe& m_hardwareProbe;

    std::atomic<uint16_t> m_httpPort;
    std::string m_multicastGroup;
    uint16_t m_multicastPort;
    std::chrono::seconds m_peerTtl;
    std::chrono::seconds m_beaconInterval;

    std::atomic<bool> m_running{false};
    int m_recvSock = -1;
    std::thread m_listenerThread;
    std::thread m_broadcasterThread;

    mutable std::mutex m_peersMutex;
    std::map<std::string, Peer> m_peers;
};

} // namespace rueckgrat::agent
