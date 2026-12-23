#include "pairing_manager.h"
#include "test_helpers.h"

using namespace rueckgrat::agent;
using namespace rueckgrat::agent::test;

int main() {
    TempDir tmp("rg_pair");
    AgentState state(tmp.path() / "state.json");
    PairingManager pairing(state);

    const std::string code = pairing.getPairingCode();
    EXPECT_EQ(code.size(), 6u);

    // Wrong code rejected
    PairingManager::PairRequest badReq;
    badReq.pairingCode = (code == "000000") ? "111111" : "000000";
    badReq.hubUrl = "https://192.168.2.10:8000";
    badReq.hubCertFingerprint = std::string(64, 'a');
    badReq.authToken = "tok-123";
    const auto badRes = pairing.pairWithHub(badReq);
    EXPECT_TRUE(!badRes.ok);
    EXPECT_TRUE(state.getMode() == AgentState::Mode::Unpaired);

    // Valid code transitions to Worker and clears code
    PairingManager::PairRequest okReq = badReq;
    okReq.pairingCode = code;
    okReq.clusterId = "cid-1";
    okReq.clusterName = "staging";
    const auto okRes = pairing.pairWithHub(okReq);
    EXPECT_TRUE(okRes.ok);
    EXPECT_TRUE(state.getMode() == AgentState::Mode::Worker);
    EXPECT_EQ(state.getClusterName(), "staging");
    EXPECT_EQ(pairing.getPairingCode(), "");

    // Second pairing attempt rejected while healthy (not orphaned)
    EXPECT_TRUE(!pairing.isOrphaned());
    EXPECT_TRUE(!pairing.pairWithHub(okReq).ok);
    EXPECT_TRUE(!pairing.resetOrphanedToUnpaired().ok);

    // 401 from Hub marks worker orphaned and allows re-pairing without a code
    pairing.recordHeartbeatFailure(401, false, "Hub returned HTTP 401");
    EXPECT_TRUE(pairing.isOrphaned());

    PairingManager::PairRequest reconnectReq;
    reconnectReq.pairingCode = "";
    reconnectReq.hubUrl = "http://192.168.2.39:14223";
    reconnectReq.authToken = "tok-new-1";
    reconnectReq.clusterId = "cid-2";
    reconnectReq.clusterName = "reinstalled";
    const auto reconnectRes = pairing.pairWithHub(reconnectReq);
    EXPECT_TRUE(reconnectRes.ok);
    EXPECT_TRUE(!pairing.isOrphaned());
    EXPECT_EQ(state.getHubUrl(), "http://192.168.2.39:14223");
    EXPECT_EQ(state.getAuthToken(), "tok-new-1");
    EXPECT_EQ(state.getClusterName(), "reinstalled");

    // 403 marks orphaned; heartbeat success clears orphaned state
    pairing.recordHeartbeatFailure(403, false, "Hub returned HTTP 403");
    EXPECT_TRUE(pairing.isOrphaned());
    pairing.recordHeartbeatSuccess();
    EXPECT_TRUE(!pairing.isOrphaned());
    EXPECT_TRUE(!pairing.pairWithHub(reconnectReq).ok);

    // TLS cert fingerprint mismatch marks orphaned immediately
    pairing.recordHeartbeatFailure(0, true, "Hub TLS certificate fingerprint mismatch");
    EXPECT_TRUE(pairing.isOrphaned());
    pairing.recordHeartbeatSuccess();
    EXPECT_TRUE(!pairing.isOrphaned());

    // Continuous unreachability marks orphaned at >= 120s, not before
    const auto t0 = std::chrono::steady_clock::now();
    pairing.recordHeartbeatFailure(0, false, "HTTP request to Hub failed", t0);
    EXPECT_TRUE(!pairing.isOrphaned());
    pairing.recordHeartbeatFailure(0, false, "HTTP request to Hub failed", t0 + std::chrono::seconds(119));
    EXPECT_TRUE(!pairing.isOrphaned());
    pairing.recordHeartbeatFailure(0, false, "HTTP request to Hub failed", t0 + std::chrono::seconds(120));
    EXPECT_TRUE(pairing.isOrphaned());

    // Orphaned worker can reset to unpaired with a fresh 6-digit code
    const auto resetRes = pairing.resetOrphanedToUnpaired();
    EXPECT_TRUE(resetRes.ok);
    EXPECT_TRUE(state.getMode() == AgentState::Mode::Unpaired);
    EXPECT_TRUE(!pairing.isOrphaned());
    EXPECT_EQ(pairing.getPairingCode().size(), 6u);

    // Test Hub promotion on fresh state
    TempDir tmpHub("rg_pair_hub");
    AgentState hubState(tmpHub.path() / "state.json");
    PairingManager hubPairing(hubState);
    const auto promo = hubPairing.promoteToHub("production", "https://hub.local:8000", std::string(64, 'b'));
    EXPECT_TRUE(promo.ok);
    EXPECT_TRUE(hubState.getMode() == AgentState::Mode::Hub);
    EXPECT_EQ(hubState.getClusterName(), "production");
    EXPECT_TRUE(!hubState.getClusterId().empty());
    EXPECT_TRUE(!hubState.getAuthToken().empty());
    EXPECT_EQ(hubPairing.getPairingCode(), "");

    return g_failures == 0 ? 0 : 1;
}
