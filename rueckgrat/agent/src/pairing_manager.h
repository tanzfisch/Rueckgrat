#pragma once

#include <mutex>
#include <string>

#include "agent_state.h"

namespace rueckgrat::agent {

class PairingManager {
public:
    struct PairRequest {
        std::string pairingCode;
        std::string hubUrl;
        std::string hubCertFingerprint;
        std::string authToken;
        std::string clusterId;
        std::string clusterName;
    };

    struct Result {
        bool ok = false;
        std::string error;
    };

    explicit PairingManager(AgentState& state);

    std::string getPairingCode() const;
    void rotatePairingCode();

    Result pairWithHub(const PairRequest& request);
    Result promoteToHub(const std::string& clusterName,
                        const std::string& hubUrl,
                        const std::string& hubCertFingerprint);

private:
    static std::string generateRandomDigits(size_t count);
    static std::string generateRandomHex(size_t byteCount);
    static bool constantTimeEquals(const std::string& a, const std::string& b);

    AgentState& m_state;
    mutable std::mutex m_mutex;
    std::string m_pairingCode;
};

} // namespace rueckgrat::agent
