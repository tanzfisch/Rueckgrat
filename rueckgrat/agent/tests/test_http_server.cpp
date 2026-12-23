#include "http_server.h"
#include "hub_client.h"
#include "test_helpers.h"

#include <algorithm>
#include <atomic>
#include <chrono>
#include <condition_variable>
#include <mutex>
#include <thread>
#include <fstream>
#include <httplib.h>
#include <nlohmann/json.hpp>

using namespace rueckgrat::agent;
using namespace rueckgrat::agent::test;


// Lightweight JS sanity check: brackets balance and string literals are closed.
inline bool hasBalancedJsSyntax(const std::string& js) {
    std::vector<char> stack;
    char quote = 0;
    for (size_t i = 0; i < js.size(); ++i) {
        const char c = js[i];
        if (quote != 0) {
            if (c == '\\') {
                ++i;
            } else if (c == quote) {
                quote = 0;
            } else if (c == '\n') {
                return false;
            }
            continue;
        }
        if (c == '\'' || c == '"') {
            quote = c;
        } else if (c == '(' || c == '{' || c == '[') {
            stack.push_back(c);
        } else if (c == ')' || c == '}' || c == ']') {
            const char open = (c == ')') ? '(' : (c == '}' ? '{' : '[');
            if (stack.empty() || stack.back() != open) {
                return false;
            }
            stack.pop_back();
        }
    }
    return quote == 0 && stack.empty();
}

int main() {
    TempDir tmp("rg_http");
    NodeIdentity identity(tmp.path());
    EXPECT_TRUE(identity.loadOrCreate());

    AgentState state(tmp.path() / "state.json");
    state.setNodeId(identity.getNodeId());

    MockCommandRunner runner([](const std::vector<std::string>&, const std::filesystem::path&) {
        return CommandRunner::Result{0, {}};
    });
    HardwareProbe probe(runner, "/");
    LanDiscovery discovery(state, identity, probe, 0);
    PairingManager pairing(state);
    StackManager stack(tmp.path(), runner);

    HttpServer server(state, identity, probe, discovery, pairing, stack, runner, 0, "127.0.0.1");
    EXPECT_TRUE(server.start());
    const uint16_t port = server.getBoundPort();
    EXPECT_TRUE(port > 0);

    httplib::SSLClient client("127.0.0.1", port);
    client.enable_server_certificate_verification(false);

    // 1. GET /api/info
    const auto infoRes = client.Get("/api/info");
    EXPECT_TRUE(infoRes && infoRes->status == 200);
    if (infoRes) {
        const auto infoJson = nlohmann::json::parse(infoRes->body);
        EXPECT_EQ(infoJson.at("node_id").get<std::string>(), identity.getNodeId());
        EXPECT_EQ(infoJson.at("mode").get<std::string>(), "unpaired");
        EXPECT_EQ(infoJson.at("cert_fingerprint").get<std::string>(), identity.getCertFingerprint());
    }

    // 2. GET / while unpaired serves bootstrap HTML with pairing code
    const auto rootUnpaired = client.Get("/");
    EXPECT_TRUE(rootUnpaired && rootUnpaired->status == 200);
    if (rootUnpaired) {
        EXPECT_TRUE(rootUnpaired->body.find("Start a new Hub here") != std::string::npos);
        EXPECT_TRUE(rootUnpaired->body.find(pairing.getPairingCode()) != std::string::npos);
    }

    // 2b. Bootstrap page offers the Source field pre-filled with the default tarball
    if (rootUnpaired) {
        EXPECT_TRUE(rootUnpaired->body.find("id=\"source\"") != std::string::npos);
        EXPECT_TRUE(rootUnpaired->body.find(StackManager::kDefaultSourceUrl) != std::string::npos);
        EXPECT_TRUE(rootUnpaired->body.find("hubLog") != std::string::npos);
    }

    // 2c. Bootstrap page carries the live deploy progress strip, build log, and script
    if (rootUnpaired) {
        for (const char* id : {"deployStrip", "deployPhase", "deployElapsed", "deployMessage",
                               "deployLogBox", "hubLog", "deployError", "hubOpen", "hubRetry"}) {
            EXPECT_TRUE(rootUnpaired->body.find(std::string("id=\"") + id + "\"") != std::string::npos);
        }
        EXPECT_TRUE(rootUnpaired->body.find("/api/bootstrap/status") != std::string::npos);
        EXPECT_TRUE(rootUnpaired->body.find("@keyframes deploy-slide") != std::string::npos);
        EXPECT_TRUE(rootUnpaired->body.find("Build log") != std::string::npos);
        // Build log has a Copy button that works over plain http too
        EXPECT_TRUE(rootUnpaired->body.find("id=\"hubLogCopy\"") != std::string::npos);
        EXPECT_TRUE(rootUnpaired->body.find("execCommand('copy')") != std::string::npos);

        const auto scriptStart = rootUnpaired->body.find("<script>");
        const auto scriptEnd = rootUnpaired->body.find("</script>");
        EXPECT_TRUE(scriptStart != std::string::npos && scriptEnd != std::string::npos && scriptEnd > scriptStart);
        if (scriptStart != std::string::npos && scriptEnd != std::string::npos && scriptEnd > scriptStart) {
            const std::string js = rootUnpaired->body.substr(scriptStart + 8, scriptEnd - scriptStart - 8);
            EXPECT_TRUE(hasBalancedJsSyntax(js));
        }
    }

    // 2d. POST /api/bootstrap/hub returns immediately; a failing build shows up in the polled
    //     deploy progress, and the node returns to unpaired for a retry.
    {
        TempDir bootDir("rg_boot");
        TempDir bootSrc("rg_boot_src");
        std::filesystem::create_directories(bootSrc.path() / "rueckgrat/hub");
        { std::ofstream df(bootSrc.path() / "rueckgrat/hub/Dockerfile"); df << "FROM scratch\n"; }

        NodeIdentity bootIdentity(bootDir.path());
        EXPECT_TRUE(bootIdentity.loadOrCreate());
        AgentState bootState(bootDir.path() / "state.json");
        std::mutex gateMutex;
        std::condition_variable gateCv;
        bool releaseBuild = false;
        std::atomic<bool> buildEntered{false};
        MockCommandRunner bootRunner([&](const std::vector<std::string>& args, const std::filesystem::path&) {
            if (args.size() >= 5 && args[4] == "up") {
                buildEntered.store(true);
                std::unique_lock<std::mutex> lock(gateMutex);
                gateCv.wait_for(lock, std::chrono::seconds(20), [&]() { return releaseBuild; });
                return CommandRunner::Result{1, "#5 ERROR: failed to solve: simulated build error\n"};
            }
            return CommandRunner::Result{0, {}};
        });
        HardwareProbe bootProbe(bootRunner, "/");
        LanDiscovery bootDiscovery(bootState, bootIdentity, bootProbe, 0);
        PairingManager bootPairing(bootState);
        StackManager bootStack(bootDir.path(), bootRunner);
        HttpServer bootServer(bootState, bootIdentity, bootProbe, bootDiscovery, bootPairing, bootStack, bootRunner, 0, "127.0.0.1");
        EXPECT_TRUE(bootServer.start());

        httplib::SSLClient bootClient("127.0.0.1", bootServer.getBoundPort());
        bootClient.enable_server_certificate_verification(false);

        const auto idleStatus = bootClient.Get("/api/bootstrap/status");
        EXPECT_TRUE(idleStatus && idleStatus->status == 200);
        if (idleStatus) {
            const auto st = nlohmann::json::parse(idleStatus->body);
            EXPECT_EQ(st.at("deploy").at("state").get<std::string>(), "idle");
            EXPECT_TRUE(!st.at("bootstrap_running").get<bool>());
        }

        const nlohmann::json bootReq = {{"cluster_name", "production"}, {"source", bootSrc.path().string()}};
        const auto postStart = std::chrono::steady_clock::now();
        const auto bootRes = bootClient.Post("/api/bootstrap/hub", bootReq.dump(), "application/json");
        const auto postMs = std::chrono::duration_cast<std::chrono::milliseconds>(
            std::chrono::steady_clock::now() - postStart).count();
        EXPECT_TRUE(bootRes && bootRes->status == 202);
        EXPECT_TRUE(postMs < 5000);
        if (bootRes) {
            const auto okJson = nlohmann::json::parse(bootRes->body);
            EXPECT_TRUE(okJson.value("started", false));
            EXPECT_TRUE(!okJson.value("hub_url", std::string{}).empty());
        }
        const std::string bootToken = bootState.getAuthToken();
        EXPECT_TRUE(!bootToken.empty());

        // While the build is blocked the page stays on the bootstrap UI and reports live progress.
        for (int i = 0; i < 100 && !buildEntered.load(); ++i) {
            std::this_thread::sleep_for(std::chrono::milliseconds(50));
        }
        EXPECT_TRUE(buildEntered.load());
        const auto rootBuilding = bootClient.Get("/");
        EXPECT_TRUE(rootBuilding && rootBuilding->status == 200);
        if (rootBuilding) {
            EXPECT_TRUE(rootBuilding->body.find("id=\"deployStrip\"") != std::string::npos);
        }
        const auto busyStatus = bootClient.Get("/api/bootstrap/status");
        EXPECT_TRUE(busyStatus && busyStatus->status == 200);
        if (busyStatus) {
            const auto st = nlohmann::json::parse(busyStatus->body);
            const auto& dep = st.at("deploy");
            EXPECT_TRUE(st.at("bootstrap_running").get<bool>());
            EXPECT_TRUE(!st.at("hub_ready").get<bool>());
            const std::string state = dep.at("state").get<std::string>();
            EXPECT_TRUE(state == "queued" || state == "building" || state == "starting");
            EXPECT_TRUE(dep.contains("message"));
            EXPECT_TRUE(dep.contains("elapsed_sec") && dep.at("elapsed_sec").get<int64_t>() >= 0);
            EXPECT_TRUE(dep.contains("error"));
            EXPECT_TRUE(dep.at("log_tail").is_array());
            EXPECT_TRUE(busyStatus->body.find(bootToken) == std::string::npos);
        }

        // A second start while one is running is refused.
        const auto dupRes = bootClient.Post("/api/bootstrap/hub", bootReq.dump(), "application/json");
        EXPECT_TRUE(dupRes && (dupRes->status == 400 || dupRes->status == 409));

        {
            std::lock_guard<std::mutex> lock(gateMutex);
            releaseBuild = true;
        }
        gateCv.notify_all();

        nlohmann::json finalStatus;
        for (int i = 0; i < 200; ++i) {
            const auto stRes = bootClient.Get("/api/bootstrap/status");
            if (stRes && stRes->status == 200) {
                finalStatus = nlohmann::json::parse(stRes->body);
                if (!finalStatus.at("bootstrap_running").get<bool>()) {
                    break;
                }
            }
            std::this_thread::sleep_for(std::chrono::milliseconds(50));
        }
        EXPECT_TRUE(finalStatus.is_object() && !finalStatus.at("bootstrap_running").get<bool>());
        if (finalStatus.is_object()) {
            const auto& dep = finalStatus.at("deploy");
            EXPECT_EQ(dep.at("state").get<std::string>(), "failed");
            EXPECT_TRUE(dep.at("error").get<std::string>().find("simulated build error") != std::string::npos);
            EXPECT_TRUE(!finalStatus.at("hub_ready").get<bool>());
            EXPECT_EQ(finalStatus.at("mode").get<std::string>(), "unpaired");
        }
        EXPECT_TRUE(bootState.getMode() == AgentState::Mode::Unpaired);
        EXPECT_TRUE(!bootPairing.getPairingCode().empty());
        const auto rootFailed = bootClient.Get("/");
        EXPECT_TRUE(rootFailed && rootFailed->status == 200);

        std::ifstream envIn(bootStack.getStackDir() / ".env");
        const std::string envText((std::istreambuf_iterator<char>(envIn)), std::istreambuf_iterator<char>());
        EXPECT_TRUE(envText.find("RUECKGRAT_SRC_DIR=\"" + std::filesystem::weakly_canonical(bootSrc.path()).string())
                    != std::string::npos);
        std::ifstream composeIn(bootStack.getStackDir() / "compose.yml");
        const std::string composeText((std::istreambuf_iterator<char>(composeIn)), std::istreambuf_iterator<char>());
        EXPECT_TRUE(composeText.find("build:") != std::string::npos);

        bool sawBuildUp = false;
        for (const auto& call : bootRunner.getInvocations()) {
            EXPECT_TRUE(std::find(call.begin(), call.end(), "pull") == call.end());
            if (std::find(call.begin(), call.end(), "up") != call.end()) {
                EXPECT_TRUE(std::find(call.begin(), call.end(), "--build") != call.end());
                sawBuildUp = true;
            }
        }
        EXPECT_TRUE(sawBuildUp);
        bootServer.stop();
    }

    // 2e. Successful async bootstrap ends in deploy state done and keeps the node as Hub.
    {
        TempDir okDir("rg_boot_ok");
        TempDir okSrc("rg_boot_ok_src");
        std::filesystem::create_directories(okSrc.path() / "rueckgrat/hub");
        { std::ofstream df(okSrc.path() / "rueckgrat/hub/Dockerfile"); df << "FROM scratch\n"; }

        NodeIdentity okIdentity(okDir.path());
        EXPECT_TRUE(okIdentity.loadOrCreate());
        AgentState okState(okDir.path() / "state.json");
        MockCommandRunner okRunner([](const std::vector<std::string>&, const std::filesystem::path&) {
            return CommandRunner::Result{0, "#9 DONE 1.2s\n Container rueckgrat_hub  Started\n"};
        });
        HardwareProbe okProbe(okRunner, "/");
        LanDiscovery okDiscovery(okState, okIdentity, okProbe, 0);
        PairingManager okPairing(okState);
        StackManager okStack(okDir.path(), okRunner);
        okStack.setAppliedRevisionCallback([&](const std::string& revision) {
            okState.setAppliedRevision(revision);
        });
        HttpServer okServer(okState, okIdentity, okProbe, okDiscovery, okPairing, okStack, okRunner, 0, "127.0.0.1");
        EXPECT_TRUE(okServer.start());

        httplib::SSLClient okClient("127.0.0.1", okServer.getBoundPort());
        okClient.enable_server_certificate_verification(false);
        // Point the Hub URL at a closed local port so the reachability probe fails fast.
        const nlohmann::json okReq = {
            {"cluster_name", "production"},
            {"source", okSrc.path().string()},
            {"hub_url", "http://127.0.0.1:9"}
        };
        const auto okRes = okClient.Post("/api/bootstrap/hub", okReq.dump(), "application/json");
        EXPECT_TRUE(okRes && okRes->status == 202);

        std::string state;
        bool sawLog = false;
        for (int i = 0; i < 200 && state != "done"; ++i) {
            const auto stRes = okClient.Get("/api/bootstrap/status");
            if (stRes && stRes->status == 200) {
                const auto st = nlohmann::json::parse(stRes->body);
                state = st.at("deploy").at("state").get<std::string>();
                for (const auto& line : st.at("deploy").at("log_tail")) {
                    if (line.get<std::string>().find("Started") != std::string::npos) {
                        sawLog = true;
                    }
                }
            }
            std::this_thread::sleep_for(std::chrono::milliseconds(50));
        }
        EXPECT_EQ(state, "done");
        EXPECT_TRUE(sawLog);
        EXPECT_TRUE(okState.getMode() == AgentState::Mode::Hub);
        EXPECT_EQ(okState.getAppliedRevision(), "bootstrap-1");
        // stop() must not hang waiting for the unreachable Hub.
        okServer.stop();
    }

    // 3. POST /api/pair with wrong code -> 403
    const nlohmann::json badPair = {
        {"pairing_code", "999999"},
        {"hub_url", "https://127.0.0.1:8000"},
        {"hub_cert_fingerprint", identity.getCertFingerprint()},
        {"auth_token", "tok-abc"},
        {"cluster_id", "c1"},
        {"cluster_name", "production"}
    };
    const auto badPairRes = client.Post("/api/pair", badPair.dump(), "application/json");
    EXPECT_TRUE(badPairRes && badPairRes->status == 403);

    // 4. POST /api/pair with valid code -> 200
    nlohmann::json goodPair = badPair;
    goodPair["pairing_code"] = pairing.getPairingCode();
    const auto goodPairRes = client.Post("/api/pair", goodPair.dump(), "application/json");
    EXPECT_TRUE(goodPairRes && goodPairRes->status == 200);

    // 5. GET / once paired -> 302 redirect to hub_url
    const auto rootPaired = client.Get("/");
    EXPECT_TRUE(rootPaired && rootPaired->status == 302);
    if (rootPaired) {
        EXPECT_EQ(rootPaired->get_header_value("Location"), "https://127.0.0.1:8000/");
    }

    // 5b. #331 POST /api/bootstrap/cancel when paired without auth -> 403 and stays paired
    {
        const auto unauthCancel = client.Post("/api/bootstrap/cancel", "", "application/json");
        EXPECT_TRUE(unauthCancel != nullptr && unauthCancel->status == 403);
        EXPECT_TRUE(state.getMode() == AgentState::Mode::Worker);
    }

    // 6. GET /api/peers once paired -> 403
    const auto peersRes = client.Get("/api/peers");
    EXPECT_TRUE(peersRes && peersRes->status == 403);

    // 7. GET /api/logs requires the bearer token assigned at pairing
    {
        const auto noAuth = client.Get("/api/logs");
        EXPECT_TRUE(noAuth && noAuth->status == 401);
        httplib::Headers wrongAuth = {{"Authorization", "Bearer wrong-token"}};
        const auto badAuth = client.Get("/api/logs", wrongAuth);
        EXPECT_TRUE(badAuth && badAuth->status == 401);
        httplib::Headers goodAuth = {{"Authorization", "Bearer " + state.getAuthToken()}};
        EXPECT_TRUE(!state.getAuthToken().empty());
        const auto logsRes = client.Get("/api/logs?tail=10&since=1h", goodAuth);
        EXPECT_TRUE(logsRes && logsRes->status == 200);
        if (logsRes && logsRes->status == 200) {
            const auto body = nlohmann::json::parse(logsRes->body);
            EXPECT_TRUE(body["entries"].is_array());
            EXPECT_TRUE(body["services"].is_array());
        }
        const auto badTail = client.Get("/api/logs?tail=abc", goodAuth);
        EXPECT_TRUE(badTail && badTail->status == 400);
        const auto badSince = client.Get("/api/logs?since=%3Bid", goodAuth);
        EXPECT_TRUE(badSince && badSince->status == 400);
        const auto badService = client.Get("/api/logs?service=hub%3Bid", goodAuth);
        EXPECT_TRUE(badService && badService->status == 400);
    }

    // #331 Authenticated POST /api/bootstrap/cancel with valid Hub Bearer token succeeds when paired
    {
        httplib::Headers authHeaders = {{"Authorization", "Bearer " + state.getAuthToken()}};
        const auto authCancel = client.Post("/api/bootstrap/cancel", authHeaders, "", "application/json");
        EXPECT_TRUE(authCancel != nullptr && authCancel->status == 200);
        EXPECT_TRUE(state.getMode() == AgentState::Mode::Unpaired);
    }

    server.stop();

    // 7. HubClient pinned TLS verification + heartbeat response parsing
    httplib::SSLServer mockHub(identity.getCertPath().c_str(), identity.getKeyPath().c_str());
    mockHub.Post("/api/cluster/heartbeat", [](const httplib::Request& req, httplib::Response& res) {
        if (req.get_header_value("Authorization") != "Bearer tok-hub") {
            res.status = 401;
            return;
        }
        const nlohmann::json resp = {
            {"desired_stack", {
                {"revision", "rev-99"},
                {"compose_yml", "services:\n  node:\n    image: test:99\n"},
                {"env_file", "FOO=bar\n"},
                {"source_url", "/home/martin/dev/Rueckgrat"},
                {"source_sha256", std::string(64, 'd')}
            }},
            {"agent_update", {
                {"version", "0.2.0"},
                {"download_url", "https://example.invalid/agent"},
                {"sha256", std::string(64, 'c')}
            }}
        };
        res.set_content(resp.dump(), "application/json");
    });

    const int hubPort = mockHub.bind_to_any_port("127.0.0.1");
    EXPECT_TRUE(hubPort > 0);
    std::thread hubThread([&]() { mockHub.listen_after_bind(); });

    AgentState hubClientState(tmp.path() / "hc_state.json");
    hubClientState.configureAsWorker(
        "c1", "production",
        "https://127.0.0.1:" + std::to_string(hubPort),
        identity.getCertFingerprint(),
        "tok-hub");

    HubClient hubClient(hubClientState, identity);
    const auto hbOk = hubClient.sendHeartbeat(probe.probe(), {});
    EXPECT_TRUE(hbOk.ok);
    EXPECT_TRUE(hbOk.desiredStack.has_value());
    if (hbOk.desiredStack.has_value()) {
        EXPECT_EQ(hbOk.desiredStack->revision, "rev-99");
        EXPECT_EQ(hbOk.desiredStack->sourceUrl, "/home/martin/dev/Rueckgrat");
        EXPECT_EQ(hbOk.desiredStack->sourceSha256, std::string(64, 'd'));
    }
    EXPECT_TRUE(hbOk.updateDirective.has_value());
    if (hbOk.updateDirective.has_value()) {
        EXPECT_EQ(hbOk.updateDirective->version, "0.2.0");
    }

    // Wrong pinned fingerprint must be rejected!
    hubClientState.configureAsWorker(
        "c1", "production",
        "https://127.0.0.1:" + std::to_string(hubPort),
        std::string(64, 'f'),
        "tok-hub");
    const auto hbBadFp = hubClient.sendHeartbeat(probe.probe(), {});
    EXPECT_TRUE(!hbBadFp.ok);

    mockHub.stop();
    hubThread.join();

    // --- Bootstrap cancel test ---
    {
        class BlockingBootRunner : public CommandRunner {
        public:
            std::atomic<bool> blockFirst{true};
            std::atomic<int> started{0};
            CommandRunner real;

            Result runStreaming(const std::vector<std::string>& args,
                                const std::filesystem::path& workingDir,
                                const OutputCallback& onOutput,
                                CancelHandle* cancelHandle = nullptr) const override {
                if (!args.empty() && args[0] == "docker") {
                    const_cast<BlockingBootRunner*>(this)->started.fetch_add(1);
                    if (const_cast<BlockingBootRunner*>(this)->blockFirst.exchange(false)) {
                        return real.runStreaming(
                            {"sh", "-c", "echo boot-step-1; sleep 30"},
                            workingDir,
                            onOutput,
                            cancelHandle);
                    }
                    if (onOutput) {
                        onOutput("Container rueckgrat_hub Started\n");
                    }
                    return {0, "Container rueckgrat_hub Started\n", false};
                }
                return {0, {}, false};
            }
        };

        TempDir cancelBootTmp("rg_http_cancel");
        NodeIdentity cancelId(cancelBootTmp.path());
        EXPECT_TRUE(cancelId.loadOrCreate());
        AgentState cancelState(cancelBootTmp.path() / "state.json");
        BlockingBootRunner cancelRunner;
        HardwareProbe cancelProbe(cancelRunner, cancelBootTmp.path());
        PairingManager cancelPairing(cancelState);
        cancelPairing.rotatePairingCode();
        const std::string codeBefore = cancelPairing.getPairingCode();
        StackManager cancelStack(cancelBootTmp.path(), cancelRunner);
        LanDiscovery cancelDisc(cancelState, cancelId, cancelProbe, 0);

        const auto fakeSrc = cancelBootTmp.path() / "src";
        std::filesystem::create_directories(fakeSrc / "rueckgrat" / "hub");
        {
            std::ofstream f(fakeSrc / "rueckgrat" / "hub" / "Dockerfile");
            f << "FROM scratch\n";
        }

        HttpServer cancelSrv(cancelState, cancelId, cancelProbe, cancelDisc,
                             cancelPairing, cancelStack, cancelRunner, 0, "127.0.0.1");
        EXPECT_TRUE(cancelSrv.start());
        const uint16_t cancelPort = cancelSrv.getBoundPort();

        httplib::SSLClient cClient("127.0.0.1", cancelPort);
        cClient.enable_server_certificate_verification(false);

        // Bootstrap HTML contains cancel button & endpoint
        const auto htmlRes = cClient.Get("/");
        EXPECT_TRUE(htmlRes != nullptr && htmlRes->status == 200);
        if (htmlRes) {
            EXPECT_TRUE(htmlRes->body.find("hubCancel") != std::string::npos);
            EXPECT_TRUE(htmlRes->body.find("/api/bootstrap/cancel") != std::string::npos);
        }

        // Start bootstrap
        const nlohmann::json bootBody = {
            {"cluster_name", "cancel-test"},
            {"source", fakeSrc.string()},
            {"hub_url", "http://127.0.0.1:19999"}
        };
        const auto startRes = cClient.Post("/api/bootstrap/hub", bootBody.dump(), "application/json");
        EXPECT_TRUE(startRes != nullptr && startRes->status == 202);

        for (int i = 0; i < 60 && cancelRunner.started.load() == 0; ++i) {
            std::this_thread::sleep_for(std::chrono::milliseconds(50));
        }
        EXPECT_EQ(cancelRunner.started.load(), 1);
        std::this_thread::sleep_for(std::chrono::milliseconds(100));

        // Cancel bootstrap
        const auto cancelRes = cClient.Post("/api/bootstrap/cancel", "", "application/json");
        EXPECT_TRUE(cancelRes != nullptr && cancelRes->status == 200);
        if (cancelRes) {
            const auto j = nlohmann::json::parse(cancelRes->body);
            EXPECT_TRUE(j.value("ok", false));
            EXPECT_TRUE(j.value("canceled", false));
            EXPECT_EQ(j.value("mode", std::string{}), std::string("unpaired"));
        }

        // Status reports canceled and node is unpaired again
        const auto stRes = cClient.Get("/api/bootstrap/status");
        EXPECT_TRUE(stRes != nullptr && stRes->status == 200);
        if (stRes) {
            const auto j = nlohmann::json::parse(stRes->body);
            EXPECT_EQ(j.value("mode", std::string{}), std::string("unpaired"));
            EXPECT_TRUE(!j.value("bootstrap_running", true));
            EXPECT_EQ(j["deploy"].value("state", std::string{}), std::string("canceled"));
            EXPECT_EQ(j["deploy"].value("message", std::string{}), std::string("Canceled by user"));
        }
        EXPECT_TRUE(!cancelPairing.getPairingCode().empty());
        (void)codeBefore;

        // #331 Unauthenticated cancel when bootstrap is no longer running -> 403
        {
            const auto idleCancel = cClient.Post("/api/bootstrap/cancel", "", "application/json");
            EXPECT_TRUE(idleCancel != nullptr && idleCancel->status == 403);
        }

        // Retrying bootstrap after cancel works immediately
        const auto retryRes = cClient.Post("/api/bootstrap/hub", bootBody.dump(), "application/json");
        EXPECT_TRUE(retryRes != nullptr && retryRes->status == 202);

        cancelSrv.stop();
    }

    // 8. Discovered Hubs on the bootstrap page link to the Hub's root (Cluster until installed, then Dashboard).
    //    The beacon's optional hub_url is used when present; older Hubs without it fall back
    //    to http://<ip>:14223 (the same default the bootstrap uses for hub_url).
    {
        TempDir linkDir("rg_hub_link");
        NodeIdentity linkIdentity(linkDir.path());
        EXPECT_TRUE(linkIdentity.loadOrCreate());
        AgentState linkState(linkDir.path() / "state.json");
        MockCommandRunner linkRunner([](const std::vector<std::string>&, const std::filesystem::path&) {
            return CommandRunner::Result{0, {}};
        });
        HardwareProbe linkProbe(linkRunner, "/");
        LanDiscovery linkDiscovery(linkState, linkIdentity, linkProbe, 0);
        PairingManager linkPairing(linkState);
        StackManager linkStack(linkDir.path(), linkRunner);

        const nlohmann::json hubWithUrl = {
            {"node_id", "hub-with-url"}, {"hostname", "hub-a"}, {"port", 8443}, {"mode", "hub"},
            {"cluster_name", "production <b>&\"x\""}, {"hub_url", "http://hub-a.lan:8000/"}
        };
        const nlohmann::json hubLegacy = {
            {"node_id", "hub-legacy"}, {"hostname", "hub-b"}, {"port", 8443}, {"mode", "hub"},
            {"cluster_name", "legacy"}
        };
        EXPECT_TRUE(linkDiscovery.ingestBeacon(hubWithUrl.dump(), "192.168.2.10"));
        EXPECT_TRUE(linkDiscovery.ingestBeacon(hubLegacy.dump(), "192.168.2.11"));

        HttpServer linkServer(linkState, linkIdentity, linkProbe, linkDiscovery, linkPairing, linkStack, linkRunner, 0, "127.0.0.1");
        EXPECT_TRUE(linkServer.start());
        httplib::SSLClient linkClient("127.0.0.1", linkServer.getBoundPort());
        linkClient.enable_server_certificate_verification(false);

        const auto peersRes = linkClient.Get("/api/peers");
        EXPECT_TRUE(peersRes && peersRes->status == 200);
        if (peersRes) {
            const auto peers = nlohmann::json::parse(peersRes->body);
            EXPECT_EQ(peers.at("hubs").size(), 2u);
            bool sawUrl = false;
            bool sawLegacy = false;
            for (const auto& hub : peers.at("hubs")) {
                if (hub.value("node_id", std::string{}) == "hub-with-url") {
                    sawUrl = hub.value("hub_url", std::string{}) == "http://hub-a.lan:8000/";
                } else if (hub.value("node_id", std::string{}) == "hub-legacy") {
                    sawLegacy = hub.contains("hub_url") && hub.value("hub_url", std::string{"?"}).empty();
                }
            }
            EXPECT_TRUE(sawUrl);
            EXPECT_TRUE(sawLegacy);
        }

        const auto pageRes = linkClient.Get("/");
        EXPECT_TRUE(pageRes && pageRes->status == 200);
        if (pageRes) {
            const std::string& page = pageRes->body;
            // Each discovered Hub becomes <a target="_blank" rel="noopener"> pointing at <hub>/
            EXPECT_TRUE(page.find("const a=document.createElement('a');") != std::string::npos);
            EXPECT_TRUE(page.find("h.hub_url:'http://'+h.ip+':14223'") != std::string::npos);
            EXPECT_TRUE(page.find("a.href=base+'/';") != std::string::npos);
            EXPECT_TRUE(page.find("a.target='_blank';a.rel='noopener';") != std::string::npos);
            // Label set via textContent, so cluster names from LAN beacons are escaped by the DOM
            EXPECT_TRUE(page.find("a.textContent=(h.cluster_name||h.hostname||'unnamed')") != std::string::npos);
            EXPECT_TRUE(page.find("Open Hub") != std::string::npos);
            EXPECT_TRUE(page.find("li.appendChild(a);") != std::string::npos);
            // Beacon-provided names never reach the page as raw HTML
            EXPECT_TRUE(page.find("production <b>") == std::string::npos);
            EXPECT_TRUE(page.find("placeholder=\"http://hub-ip:14223\"") != std::string::npos);

            const auto scriptStart = page.find("<script>");
            const auto scriptEnd = page.find("</script>");
            EXPECT_TRUE(scriptStart != std::string::npos && scriptEnd != std::string::npos && scriptEnd > scriptStart);
            if (scriptStart != std::string::npos && scriptEnd != std::string::npos && scriptEnd > scriptStart) {
                EXPECT_TRUE(hasBalancedJsSyntax(page.substr(scriptStart + 8, scriptEnd - scriptStart - 8)));
            }
        }

        linkServer.stop();
    }

    // 9. Orphaned worker recovery page, /api/pair reconnect without code, and /api/unpair
    {
        TempDir tmpOrphan("rg_http_orphan");
        NodeIdentity orphanId(tmpOrphan.path());
        EXPECT_TRUE(orphanId.loadOrCreate());

        AgentState orphanState(tmpOrphan.path() / "state.json");
        orphanState.setNodeId(orphanId.getNodeId());
        HardwareProbe orphanProbe(runner, "/");
        LanDiscovery orphanDiscovery(orphanState, orphanId, orphanProbe, 0);
        PairingManager orphanPairing(orphanState);
        StackManager orphanStack(tmpOrphan.path(), runner);

        HttpServer orphanServer(
            orphanState, orphanId, orphanProbe, orphanDiscovery, orphanPairing, orphanStack, runner, 0, "127.0.0.1");
        EXPECT_TRUE(orphanServer.start());
        httplib::SSLClient orphanClient("127.0.0.1", orphanServer.getBoundPort());
        orphanClient.enable_server_certificate_verification(false);

        // Pair initially as worker
        nlohmann::json initPair = {
            {"pairing_code", orphanPairing.getPairingCode()},
            {"hub_url", "http://192.168.2.39:14223"},
            {"auth_token", "tok-old"},
            {"cluster_id", "cid-old"},
            {"cluster_name", "home"}
        };
        const auto initRes = orphanClient.Post("/api/pair", initPair.dump(), "application/json");
        EXPECT_TRUE(initRes && initRes->status == 200);

        // Healthy worker rejects /api/pair (409) and /api/unpair (403)
        nlohmann::json reconnectBody = {
            {"pairing_code", ""},
            {"hub_url", "http://192.168.2.50:14223"},
            {"auth_token", "tok-new"},
            {"cluster_id", "cid-new"},
            {"cluster_name", "home-new"}
        };
        const auto healthyPair = orphanClient.Post("/api/pair", reconnectBody.dump(), "application/json");
        EXPECT_TRUE(healthyPair && healthyPair->status == 409);
        const auto healthyUnpair = orphanClient.Post("/api/unpair", "{}", "application/json");
        EXPECT_TRUE(healthyUnpair && healthyUnpair->status == 403);

        // Mark orphaned via 401 -> /api/info reports orphaned=true and GET / serves recovery page (200)
        orphanPairing.recordHeartbeatFailure(401, false, "Hub returned HTTP 401");
        const auto infoOrphan = orphanClient.Get("/api/info");
        EXPECT_TRUE(infoOrphan && infoOrphan->status == 200);
        if (infoOrphan) {
            const auto j = nlohmann::json::parse(infoOrphan->body);
            EXPECT_TRUE(j.value("orphaned", false));
        }

        const auto orphanPage = orphanClient.Get("/");
        EXPECT_TRUE(orphanPage && orphanPage->status == 200);
        if (orphanPage) {
            EXPECT_TRUE(orphanPage->body.find("Reset to unpaired") != std::string::npos);
            const auto sStart = orphanPage->body.find("<script>");
            const auto sEnd = orphanPage->body.find("<\/script>");
            EXPECT_TRUE(sStart != std::string::npos && sEnd != std::string::npos && sEnd > sStart);
            if (sStart != std::string::npos && sEnd != std::string::npos && sEnd > sStart) {
                EXPECT_TRUE(hasBalancedJsSyntax(orphanPage->body.substr(sStart + 8, sEnd - sStart - 8)));
            }
        }

        // Reconnect via /api/pair with empty pairing_code succeeds and clears orphaned state
        const auto rePair = orphanClient.Post("/api/pair", reconnectBody.dump(), "application/json");
        EXPECT_TRUE(rePair && rePair->status == 200);
        EXPECT_TRUE(!orphanPairing.isOrphaned());
        const auto afterRoot = orphanClient.Get("/");
        EXPECT_TRUE(afterRoot && afterRoot->status == 302);
        if (afterRoot) {
            EXPECT_EQ(afterRoot->get_header_value("Location"), "http://192.168.2.50:14223/");
        }

        // Orphan again and reset via POST /api/unpair -> returns to unpaired
        orphanPairing.recordHeartbeatFailure(403, false, "Hub returned HTTP 403");
        const auto unpairRes = orphanClient.Post("/api/unpair", "{}", "application/json");
        EXPECT_TRUE(unpairRes && unpairRes->status == 200);
        EXPECT_TRUE(orphanState.getMode() == AgentState::Mode::Unpaired);

        orphanServer.stop();
    }

    return g_failures == 0 ? 0 : 1;
}
