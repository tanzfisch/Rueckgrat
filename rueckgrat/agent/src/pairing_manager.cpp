#include "pairing_manager.h"

#include <iomanip>
#include <sstream>
#include <vector>

#include <openssl/crypto.h>
#include <openssl/rand.h>

namespace rueckgrat::agent {

PairingManager::PairingManager(AgentState& state)
    : m_state(state) {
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

PairingManager::Result PairingManager::pairWithHub(const PairRequest& request) {
    std::lock_guard<std::mutex> lock(m_mutex);

    if (m_state.getMode() != AgentState::Mode::Unpaired) {
        return {false, "Node is already paired"};
    }

    if (!constantTimeEquals(request.pairingCode, m_pairingCode)) {
        return {false, "Invalid pairing code"};
    }

    const bool isHttps = request.hubUrl.rfind("https://", 0) == 0;
    if (request.hubUrl.empty() || request.authToken.empty() || (isHttps && request.hubCertFingerprint.empty())) {
        return {false, "Missing hub_url, hub_cert_fingerprint, or auth_token"};
    }

    m_state.configureAsWorker(
        request.clusterId,
        request.clusterName,
        request.hubUrl,
        request.hubCertFingerprint,
        request.authToken);

    if (!m_state.save()) {
        m_state.resetToUnpaired();
        return {false, "Failed to persist paired state"};
    }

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
