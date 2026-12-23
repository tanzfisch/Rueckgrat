#pragma once

#include <chrono>
#include <mutex>
#include <optional>
#include <string>

#include "agent_state.h"

namespace rueckgrat::agent {

class PairingManager {
public:
    static constexpr std::chrono::seconds kOrphanUnreachableThreshold{120};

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

    struct OrphanStatus {
        bool orphaned = false;
        std::string reason;
    };

    explicit PairingManager(
        AgentState& state,
        std::chrono::seconds orphanUnreachableThreshold = kOrphanUnreachableThreshold);

    std::string getPairingCode() const;
    void rotatePairingCode();

    void recordHeartbeatSuccess();
    void recordHeartbeatFailure(
        int httpStatus,
        bool certMismatch,
        const std::string& error,
        std::chrono::steady_clock::time_point now = std::chrono::steady_clock::now());

    OrphanStatus getOrphanStatus() const;
    bool isOrphaned() const;

    Result pairWithHub(const PairRequest& request);
    Result resetOrphanedToUnpaired();
    Result promoteToHub(const std::string& clusterName,
                        const std::string& hubUrl,
                        const std::string& hubCertFingerprint);

private:
    void clearOrphanStateLocked();
    static std::string generateRandomDigits(size_t count);
    static std::string generateRandomHex(size_t byteCount);
    static bool constantTimeEquals(const std::string& a, const std::string& b);

    AgentState& m_state;
    std::chrono::seconds m_orphanUnreachableThreshold;
    mutable std::mutex m_mutex;
    std::string m_pairingCode;
    bool m_orphaned = false;
    std::string m_orphanReason;
    std::optional<std::chrono::steady_clock::time_point> m_unreachableSince;
};

} // namespace rueckgrat::agent
