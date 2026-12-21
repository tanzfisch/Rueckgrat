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

    // Second pairing attempt rejected
    EXPECT_TRUE(!pairing.pairWithHub(okReq).ok);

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
