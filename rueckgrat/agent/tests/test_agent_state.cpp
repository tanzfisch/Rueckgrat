#include "agent_state.h"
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

    reloaded.resetToUnpaired();
    EXPECT_TRUE(reloaded.getMode() == AgentState::Mode::Unpaired);
    EXPECT_EQ(reloaded.getAuthToken(), "");

    return g_failures == 0 ? 0 : 1;
}
