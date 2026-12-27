#include "agent_state.h"
#include "hub_client.h"
#include "test_helpers.h"

#include <sys/stat.h>

using namespace rueckgrat::agent;
using namespace rueckgrat::agent::test;

int main() {
    TempDir tmp("rg_state");
    const auto stateFile = tmp.path() / "state.json";

    AgentState state(stateFile);
    EXPECT_TRUE(!state.load());
    EXPECT_TRUE(state.getMode() == AgentState::Mode::Unpaired);

    state.setNodeId("node-1234");
    state.configureAsWorker("cluster-abc", "production", "https://192.168.2.10:8000", "deadbeef", "secret-token");
    state.setAppliedRevision("rev-42");
    EXPECT_TRUE(state.save());

    struct stat st{};
    EXPECT_EQ(::stat(stateFile.c_str(), &st), 0);
    EXPECT_EQ((st.st_mode & 0777), 0600u);
    EXPECT_TRUE(!std::filesystem::exists(tmp.path() / "state.json.tmp"));

    AgentState reloaded(stateFile);
    EXPECT_TRUE(reloaded.load());
    EXPECT_TRUE(reloaded.getMode() == AgentState::Mode::Worker);
    EXPECT_EQ(reloaded.getNodeId(), "node-1234");
    EXPECT_EQ(reloaded.getClusterId(), "cluster-abc");
    EXPECT_EQ(reloaded.getClusterName(), "production");
    EXPECT_EQ(reloaded.getHubUrl(), "https://192.168.2.10:8000");
    EXPECT_EQ(reloaded.getHubCertFingerprint(), "deadbeef");
    EXPECT_EQ(reloaded.getAuthToken(), "secret-token");
    EXPECT_EQ(reloaded.getAppliedRevision(), "rev-42");

    const std::string fp64(64, 'a');
    reloaded.setHubEndpoint("https://192.168.2.39", fp64);
    EXPECT_TRUE(reloaded.save());
    AgentState upgraded(stateFile);
    EXPECT_TRUE(upgraded.load());
    EXPECT_EQ(upgraded.getHubUrl(), "https://192.168.2.39");
    EXPECT_EQ(upgraded.getHubCertFingerprint(), fp64);

    const std::string hbBody = std::string("{\"ok\":true,\"hub_endpoint\":{\"hub_url\":\"https://192.168.2.39\",\"hub_cert_fingerprint\":\"") + std::string(64, 'B') + "\"}}";
    const auto hb = HubClient::parseHeartbeatResponse(hbBody, 200);
    EXPECT_TRUE(hb.ok);
    EXPECT_TRUE(hb.hubEndpoint.has_value());
    EXPECT_EQ(hb.hubEndpoint->hubUrl, "https://192.168.2.39");
    EXPECT_EQ(hb.hubEndpoint->hubCertFingerprint, std::string(64, 'b'));

    reloaded.resetToUnpaired();
    EXPECT_TRUE(reloaded.getMode() == AgentState::Mode::Unpaired);
    EXPECT_EQ(reloaded.getAuthToken(), "");

    return g_failures == 0 ? 0 : 1;
}
