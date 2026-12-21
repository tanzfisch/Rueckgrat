#include "lan_discovery.h"

#include <arpa/inet.h>
#include <array>
#include <cerrno>
#include <cstring>
#include <netinet/in.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <unistd.h>

namespace rueckgrat::agent {

nlohmann::json LanDiscovery::Peer::toJson() const {
    return nlohmann::json{
        {"node_id", nodeId},
        {"hostname", hostname},
        {"ip", ip},
        {"port", port},
        {"mode", AgentState::modeToString(mode)},
        {"cluster_id", clusterId},
        {"cluster_name", clusterName},
        {"cert_fingerprint", certFingerprint},
        {"hub_url", hubUrl},
        {"hardware", hardware.toJson()}
    };
}

LanDiscovery::LanDiscovery(const AgentState& state,
                           const NodeIdentity& identity,
                           const HardwareProbe& hardwareProbe,
                           uint16_t httpPort,
                           std::string multicastGroup,
                           uint16_t multicastPort,
                           std::chrono::seconds peerTtl,
                           std::chrono::seconds beaconInterval)
    : m_state(state),
      m_identity(identity),
      m_hardwareProbe(hardwareProbe),
      m_httpPort(httpPort),
      m_multicastGroup(std::move(multicastGroup)),
      m_multicastPort(multicastPort),
      m_peerTtl(peerTtl),
      m_beaconInterval(beaconInterval) {}

LanDiscovery::~LanDiscovery() {
    stop();
}

void LanDiscovery::setHttpPort(uint16_t httpPort) {
    m_httpPort.store(httpPort);
}

bool LanDiscovery::start() {
    if (m_running.exchange(true)) {
        return true;
    }

    m_recvSock = ::socket(AF_INET, SOCK_DGRAM, 0);
    if (m_recvSock < 0) {
        m_running.store(false);
        return false;
    }

    int reuse = 1;
    ::setsockopt(m_recvSock, SOL_SOCKET, SO_REUSEADDR, &reuse, sizeof(reuse));
#ifdef SO_REUSEPORT
    ::setsockopt(m_recvSock, SOL_SOCKET, SO_REUSEPORT, &reuse, sizeof(reuse));
#endif

    timeval timeout{};
    timeout.tv_sec = 0;
    timeout.tv_usec = 500000;
    ::setsockopt(m_recvSock, SOL_SOCKET, SO_RCVTIMEO, &timeout, sizeof(timeout));

    sockaddr_in bindAddr{};
    bindAddr.sin_family = AF_INET;
    bindAddr.sin_addr.s_addr = htonl(INADDR_ANY);
    bindAddr.sin_port = htons(m_multicastPort);

    if (::bind(m_recvSock, reinterpret_cast<sockaddr*>(&bindAddr), sizeof(bindAddr)) < 0) {
        ::close(m_recvSock);
        m_recvSock = -1;
        m_running.store(false);
        return false;
    }

    ip_mreq mreq{};
    ::inet_pton(AF_INET, m_multicastGroup.c_str(), &mreq.imr_multiaddr);
    mreq.imr_interface.s_addr = htonl(INADDR_ANY);
    ::setsockopt(m_recvSock, IPPROTO_IP, IP_ADD_MEMBERSHIP, &mreq, sizeof(mreq));

    m_listenerThread = std::thread(&LanDiscovery::listenLoop, this);
    m_broadcasterThread = std::thread(&LanDiscovery::broadcastLoop, this);
    return true;
}

void LanDiscovery::stop() {
    if (!m_running.exchange(false)) {
        return;
    }

    if (m_listenerThread.joinable()) {
        m_listenerThread.join();
    }
    if (m_broadcasterThread.joinable()) {
        m_broadcasterThread.join();
    }
    if (m_recvSock >= 0) {
        ::close(m_recvSock);
        m_recvSock = -1;
    }
}

nlohmann::json LanDiscovery::buildBeaconJson() const {
    return nlohmann::json{
        {"node_id", m_identity.getNodeId()},
        {"hostname", getLocalHostname()},
        {"port", m_httpPort.load()},
        {"mode", AgentState::modeToString(m_state.getMode())},
        {"cluster_id", m_state.getClusterId()},
        {"cluster_name", m_state.getClusterName()},
        {"cert_fingerprint", m_identity.getCertFingerprint()},
        {"hub_url", m_state.getMode() == AgentState::Mode::Hub ? m_state.getHubUrl() : std::string{}},
        {"hardware", m_hardwareProbe.probe().toJson()}
    };
}

bool LanDiscovery::ingestBeacon(const std::string& payload,
                                const std::string& senderIp,
                                std::chrono::steady_clock::time_point now) {
    nlohmann::json data;
    try {
        data = nlohmann::json::parse(payload);
    } catch (const std::exception&) {
        return false;
    }

    if (!data.is_object()) {
        return false;
    }

    const std::string nodeId = data.value("node_id", std::string{});
    if (nodeId.empty() || nodeId == m_identity.getNodeId()) {
        return false;
    }

    Peer peer;
    peer.nodeId = nodeId;
    peer.hostname = data.value("hostname", std::string{});
    peer.ip = senderIp;
    peer.port = data.value("port", uint16_t{0});
    peer.mode = AgentState::modeFromString(data.value("mode", std::string("unpaired")));
    peer.clusterId = data.value("cluster_id", std::string{});
    peer.clusterName = data.value("cluster_name", std::string{});
    peer.certFingerprint = data.value("cert_fingerprint", std::string{});
    if (data.contains("hub_url") && data["hub_url"].is_string()) {
        peer.hubUrl = data["hub_url"].get<std::string>();
    }
    if (data.contains("hardware")) {
        peer.hardware = HardwareProbe::Snapshot::fromJson(data["hardware"]);
    }
    peer.lastSeen = now;

    std::lock_guard<std::mutex> lock(m_peersMutex);
    m_peers[peer.nodeId] = std::move(peer);
    return true;
}

void LanDiscovery::pruneExpired(std::chrono::steady_clock::time_point now) {
    std::lock_guard<std::mutex> lock(m_peersMutex);
    for (auto it = m_peers.begin(); it != m_peers.end();) {
        if (now - it->second.lastSeen > m_peerTtl) {
            it = m_peers.erase(it);
        } else {
            ++it;
        }
    }
}

std::vector<LanDiscovery::Peer> LanDiscovery::getPeers() const {
    const auto now = std::chrono::steady_clock::now();
    std::vector<Peer> result;
    std::lock_guard<std::mutex> lock(m_peersMutex);
    for (const auto& [id, peer] : m_peers) {
        if (now - peer.lastSeen <= m_peerTtl) {
            result.push_back(peer);
        }
    }
    return result;
}

std::vector<LanDiscovery::Peer> LanDiscovery::getHubPeers() const {
    const auto now = std::chrono::steady_clock::now();
    std::vector<Peer> result;
    std::lock_guard<std::mutex> lock(m_peersMutex);
    for (const auto& [id, peer] : m_peers) {
        if (peer.mode == AgentState::Mode::Hub && now - peer.lastSeen <= m_peerTtl) {
            result.push_back(peer);
        }
    }
    return result;
}

std::string LanDiscovery::getLocalHostname() {
    std::array<char, 256> buf{};
    if (::gethostname(buf.data(), buf.size() - 1) == 0) {
        return std::string(buf.data());
    }
    return "unknown";
}

void LanDiscovery::listenLoop() {
    std::array<char, 8192> buffer{};
    while (m_running.load()) {
        sockaddr_in senderAddr{};
        socklen_t senderLen = sizeof(senderAddr);
        const ssize_t received = ::recvfrom(
            m_recvSock,
            buffer.data(),
            buffer.size(),
            0,
            reinterpret_cast<sockaddr*>(&senderAddr),
            &senderLen);

        if (received > 0) {
            std::array<char, INET_ADDRSTRLEN> ipBuf{};
            ::inet_ntop(AF_INET, &senderAddr.sin_addr, ipBuf.data(), ipBuf.size());
            ingestBeacon(std::string(buffer.data(), static_cast<size_t>(received)), ipBuf.data());
        }

        pruneExpired();
    }
}

void LanDiscovery::broadcastLoop() {
    while (m_running.load()) {
        sendBeaconOnce();

        const auto deadline = std::chrono::steady_clock::now() + m_beaconInterval;
        while (m_running.load() && std::chrono::steady_clock::now() < deadline) {
            std::this_thread::sleep_for(std::chrono::milliseconds(200));
        }
    }
}

void LanDiscovery::sendBeaconOnce() const {
    const int sock = ::socket(AF_INET, SOCK_DGRAM, 0);
    if (sock < 0) {
        return;
    }

    unsigned char ttl = 1;
    ::setsockopt(sock, IPPROTO_IP, IP_MULTICAST_TTL, &ttl, sizeof(ttl));

    sockaddr_in destAddr{};
    destAddr.sin_family = AF_INET;
    destAddr.sin_port = htons(m_multicastPort);
    ::inet_pton(AF_INET, m_multicastGroup.c_str(), &destAddr.sin_addr);

    const std::string payload = buildBeaconJson().dump();
    ::sendto(sock,
             payload.data(),
             payload.size(),
             0,
             reinterpret_cast<const sockaddr*>(&destAddr),
             sizeof(destAddr));
    ::close(sock);
}

} // namespace rueckgrat::agent
