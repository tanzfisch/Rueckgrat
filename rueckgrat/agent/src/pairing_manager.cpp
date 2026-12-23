#include "pairing_manager.h"

#include <iomanip>
#include <sstream>
#include <vector>

#include <openssl/crypto.h>
#include <openssl/rand.h>

namespace rueckgrat::agent {

PairingManager::PairingManager(AgentState& state, std::chrono::seconds orphanUnreachableThreshold)
    : m_state(state),
      m_orphanUnreachableThreshold(orphanUnreachableThreshold) {
    if (m_state.getMode() == AgentState::Mode::Unpaired) {
        m_pairingCode = generateRandomDigits(6);
    }
}

std::string PairingManager::getPairingCode() const {
    std::lock_guard<std::mutex> lock(m_mutex);
    if (m_state.getMode() != AgentState::Mode::Unpaired) {
        return {};
    }
    return m_pairingCode;
}

void PairingManager::rotatePairingCode() {
    std::lock_guard<std::mutex> lock(m_mutex);
    if (m_state.getMode() == AgentState::Mode::Unpaired) {
        m_pairingCode = generateRandomDigits(6);
    } else {
        m_pairingCode.clear();
    }
}

void PairingManager::clearOrphanStateLocked() {
    m_orphaned = false;
    m_orphanReason.clear();
    m_unreachableSince.reset();
}

void PairingManager::recordHeartbeatSuccess() {
    std::lock_guard<std::mutex> lock(m_mutex);
    clearOrphanStateLocked();
}

void PairingManager::recordHeartbeatFailure(int httpStatus,
                                            bool certMismatch,
                                            const std::string& error,
                                            std::chrono::steady_clock::time_point now) {
    std::lock_guard<std::mutex> lock(m_mutex);
    if (m_state.getMode() != AgentState::Mode::Worker) {
        clearOrphanStateLocked();
        return;
    }

    if (httpStatus == 401 || httpStatus == 403) {
        m_orphaned = true;
        m_orphanReason = "Configured Hub rejected this node's credentials (HTTP " + std::to_string(httpStatus) + ")";
        return;
    }

    if (certMismatch) {
        m_orphaned = true;
        m_orphanReason = "Configured Hub TLS certificate fingerprint mismatch";
        return;
    }

    if (!m_unreachableSince.has_value()) {
        m_unreachableSince = now;
    }
    if (now - *m_unreachableSince >= m_orphanUnreachableThreshold) {
        m_orphaned = true;
        m_orphanReason = error.empty()
            ? "Configured Hub has been unreachable"
            : ("Configured Hub unreachable: " + error);
    }
}

PairingManager::OrphanStatus PairingManager::getOrphanStatus() const {
    std::lock_guard<std::mutex> lock(m_mutex);
    if (m_state.getMode() != AgentState::Mode::Worker) {
        return {false, {}};
    }
    return {m_orphaned, m_orphanReason};
}

bool PairingManager::isOrphaned() const {
    return getOrphanStatus().orphaned;
}

PairingManager::Result PairingManager::resetOrphanedToUnpaired() {
    std::lock_guard<std::mutex> lock(m_mutex);
    if (m_state.getMode() != AgentState::Mode::Worker || !m_orphaned) {
        return {false, "Node is not orphaned"};
    }

    m_state.resetToUnpaired();
    if (!m_state.save()) {
        return {false, "Failed to persist unpaired state"};
    }
    clearOrphanStateLocked();
    m_pairingCode = generateRandomDigits(6);
    return {true, {}};
}

PairingManager::Result PairingManager::pairWithHub(const PairRequest& request) {
    std::lock_guard<std::mutex> lock(m_mutex);

    const auto mode = m_state.getMode();
    if (mode == AgentState::Mode::Unpaired) {
        if (!constantTimeEquals(request.pairingCode, m_pairingCode)) {
            return {false, "Invalid pairing code"};
        }
    } else if (mode == AgentState::Mode::Worker) {
        if (!m_orphaned) {
            return {false, "Node is already paired with an active Hub"};
        }
    } else {
        return {false, "Node is already configured as a Hub"};
    }

    const bool isHttps = request.hubUrl.rfind("https://", 0) == 0;
    if (request.hubUrl.empty() || request.authToken.empty() || (isHttps && request.hubCertFingerprint.empty())) {
        return {false, "Missing hub_url, hub_cert_fingerprint, or auth_token"};
    }

    const std::string prevClusterId = m_state.getClusterId();
    const std::string prevClusterName = m_state.getClusterName();
    const std::string prevHubUrl = m_state.getHubUrl();
    const std::string prevHubCertFp = m_state.getHubCertFingerprint();
    const std::string prevAuthToken = m_state.getAuthToken();

    m_state.configureAsWorker(
        request.clusterId,
        request.clusterName,
        request.hubUrl,
        request.hubCertFingerprint,
        request.authToken);

    if (!m_state.save()) {
        if (mode == AgentState::Mode::Worker) {
            m_state.configureAsWorker(prevClusterId, prevClusterName, prevHubUrl, prevHubCertFp, prevAuthToken);
        } else {
            m_state.resetToUnpaired();
        }
        return {false, "Failed to persist paired state"};
    }

    clearOrphanStateLocked();
    m_pairingCode.clear();
    return {true, {}};
}

PairingManager::Result PairingManager::promoteToHub(const std::string& clusterName,
                                                    const std::string& hubUrl,
                                                    const std::string& hubCertFingerprint) {
    std::lock_guard<std::mutex> lock(m_mutex);

    if (m_state.getMode() != AgentState::Mode::Unpaired) {
        return {false, "Node is already configured"};
    }

    if (clusterName.empty()) {
        return {false, "cluster_name must not be empty"};
    }

    if (hubUrl.empty()) {
        return {false, "hub_url must not be empty"};
    }

    const std::string clusterId = generateRandomHex(8);
    const std::string authToken = generateRandomHex(32);

    m_state.configureAsHub(
        clusterId,
        clusterName,
        hubUrl,
        hubCertFingerprint,
        authToken);

    if (!m_state.save()) {
        m_state.resetToUnpaired();
        return {false, "Failed to persist hub state"};
    }

    m_pairingCode.clear();
    return {true, {}};
}

std::string PairingManager::generateRandomDigits(size_t count) {
    std::string digits;
    digits.reserve(count);
    while (digits.size() < count) {
        unsigned char byte = 0;
        if (RAND_bytes(&byte, 1) != 1) {
            byte = 0;
        }
        if (byte < 250) {
            digits.push_back(static_cast<char>('0' + (byte % 10)));
        }
    }
    return digits;
}

std::string PairingManager::generateRandomHex(size_t byteCount) {
    std::vector<unsigned char> bytes(byteCount, 0);
    RAND_bytes(bytes.data(), static_cast<int>(bytes.size()));

    std::ostringstream oss;
    oss << std::hex << std::setfill('0');
    for (unsigned char b : bytes) {
        oss << std::setw(2) << static_cast<unsigned int>(b);
    }
    return oss.str();
}

bool PairingManager::constantTimeEquals(const std::string& a, const std::string& b) {
    if (a.size() != b.size() || a.empty()) {
        return false;
    }
    return CRYPTO_memcmp(a.data(), b.data(), a.size()) == 0;
}

} // namespace rueckgrat::agent
