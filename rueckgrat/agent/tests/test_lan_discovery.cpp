#include "lan_discovery.h"
#include "test_helpers.h"

using namespace rueckgrat::agent;
using namespace rueckgrat::agent::test;

int main() {
    TempDir tmp("rg_disc");
    NodeIdentity identity(tmp.path());
    EXPECT_TRUE(identity.loadOrCreate());

    AgentState state(tmp.path() / "state.json");
    state.setNodeId(identity.getNodeId());

    MockCommandRunner runner([](const std::vector<std::string>&, const std::filesystem::path&) {
        return CommandRunner::Result{1, {}};
    });
    HardwareProbe probe(runner, "/");

    LanDiscovery discovery(state, identity, probe, 8443,
                           LanDiscovery::kDefaultMulticastGroup,
                           LanDiscovery::kDefaultMulticastPort,
                           std::chrono::seconds(10));

    const auto beacon = discovery.buildBeaconJson();
    EXPECT_EQ(beacon.at("node_id").get<std::string>(), identity.getNodeId());
    EXPECT_EQ(beacon.at("port").get<uint16_t>(), 8443u);
    EXPECT_EQ(beacon.at("mode").get<std::string>(), "unpaired");

    const auto t0 = std::chrono::steady_clock::now();

    // Own beacon must be ignored
    EXPECT_TRUE(!discovery.ingestBeacon(beacon.dump(), "192.168.2.39", t0));

    // Hub peer beacon
    nlohmann::json hubBeacon = {
        {"node_id", "hub-node-001"},
        {"hostname", "hub-box"},
        {"port", 8443},
        {"mode", "hub"},
        {"cluster_id", "c-prod"},
        {"cluster_name", "production"},
        {"cert_fingerprint", "aaaa"},
        {"hardware", {{"cpu_cores", 8}, {"ram_total_mb", 32768}}}
    };
    EXPECT_TRUE(discovery.ingestBeacon(hubBeacon.dump(), "192.168.2.10", t0));

    // Unpaired peer beacon
    nlohmann::json workerBeacon = {
        {"node_id", "worker-node-002"},
        {"hostname", "gpu-box"},
        {"port", 8443},
        {"mode", "unpaired"},
        {"cert_fingerprint", "bbbb"}
    };
    EXPECT_TRUE(discovery.ingestBeacon(workerBeacon.dump(), "192.168.2.20", t0));

    EXPECT_EQ(discovery.getPeers().size(), 2u);
    EXPECT_EQ(discovery.getHubPeers().size(), 1u);
    if (!discovery.getHubPeers().empty()) {
        EXPECT_EQ(discovery.getHubPeers()[0].clusterName, "production");
        EXPECT_EQ(discovery.getHubPeers()[0].ip, "192.168.2.10");
    }

    // Expire after TTL
    discovery.pruneExpired(t0 + std::chrono::seconds(11));
    EXPECT_EQ(discovery.getPeers().size(), 0u);

    return g_failures == 0 ? 0 : 1;
}
