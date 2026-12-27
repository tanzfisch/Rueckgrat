#include <sys/stat.h>
#include "hub_client.h"
#include "stack_manager.h"
#include "self_updater.h"
#include "test_helpers.h"

#include <algorithm>
#include <atomic>
#include <chrono>
#include <mutex>
#include <fstream>
#include <sys/stat.h>
#include <thread>

#include <httplib.h>

using namespace rueckgrat::agent;
using namespace rueckgrat::agent::test;

namespace {

std::string readFile(const std::filesystem::path& path) {
    std::ifstream in(path, std::ios::binary);
    return std::string((std::istreambuf_iterator<char>(in)), std::istreambuf_iterator<char>());
}

void writeFile(const std::filesystem::path& path, const std::string& content) {
    std::filesystem::create_directories(path.parent_path());
    std::ofstream out(path, std::ios::binary);
    out << content;
}

bool containsArg(const std::vector<std::string>& args, const std::string& value) {
    return std::find(args.begin(), args.end(), value) != args.end();
}

// Creates <dir>/<name> laid out like a Rueckgrat checkout.
void makeFakeCheckout(const std::filesystem::path& root) {
    writeFile(root / "rueckgrat/hub/Dockerfile", "FROM scratch\n");
    writeFile(root / "characters/assistant.json", "{}\n");
    writeFile(root / "changelog.md", "Changelog\n");
}

} // namespace

int main() {
    TempDir tmp("rg_stack");

    bool failNextUp = false;
    std::string upFailureOutput;
    const CommandRunner realRunner;
    MockCommandRunner runner([&](const std::vector<std::string>& args, const std::filesystem::path& wd) {
        if (!args.empty() && args[0] == "tar") {
            return realRunner.run(args, wd);
        }
        if (args.size() >= 5 && args[4] == "ps") {
            return CommandRunner::Result{
                0,
                "{\"Name\":\"rueckgrat_hub\",\"Service\":\"hub\",\"State\":\"running\",\"Health\":\"healthy\"}\n"
            };
        }
        if (failNextUp && args.size() >= 5 && args[4] == "up") {
            failNextUp = false;
            return CommandRunner::Result{1, upFailureOutput.empty() ? "simulated compose up failure\n" : upFailureOutput};
        }
        return CommandRunner::Result{0, "ok\n"};
    });

    StackManager manager(tmp.path(), runner);

    // Reject path traversal
    StackManager::StackFiles unsafe;
    unsafe.revision = "bad";
    unsafe.composeYml = "services: {}\n";
    unsafe.extraFiles["../escape.txt"] = "nope";
    EXPECT_TRUE(!manager.apply(unsafe).ok);

    // Apply rev 1
    StackManager::StackFiles rev1;
    rev1.revision = "rev-1";
    rev1.composeYml = "services:\n  hub:\n    image: test:1\n";
    rev1.envFile = "SECRET=abc\n";
    rev1.extraFiles["config/app.json"] = "{\"v\":1}\n";
    const auto res1 = manager.apply(rev1);
    EXPECT_TRUE(res1.ok);
    EXPECT_TRUE(std::filesystem::exists(manager.getStackDir() / "compose.yml"));
    EXPECT_TRUE(std::filesystem::exists(manager.getStackDir() / "config/app.json"));

    struct stat envStat{};
    EXPECT_EQ(::stat((manager.getStackDir() / ".env").c_str(), &envStat), 0);
    EXPECT_EQ((envStat.st_mode & 0777), 0600u);

    // docker compose pull is gone; up builds locally.
    bool sawBuild = false;
    for (const auto& call : runner.getInvocations()) {
        EXPECT_TRUE(!containsArg(call, "pull"));
        if (containsArg(call, "up")) {
            EXPECT_TRUE(containsArg(call, "--build"));
            EXPECT_TRUE(containsArg(call, "--remove-orphans"));
            sawBuild = true;
        }
    }
    EXPECT_TRUE(sawBuild);

    // Container status parsing
    const auto statuses = manager.getContainerStatuses();
    EXPECT_EQ(statuses.size(), 1u);
    if (!statuses.empty()) {
        EXPECT_EQ(statuses[0].name, "rueckgrat_hub");
        EXPECT_EQ(statuses[0].state, "running");
        EXPECT_EQ(statuses[0].health, "healthy");
    }

    // Apply rev 2 with simulated compose up failure -> automatic rollback to rev 1,
    // and the compose output ends up in the error.
    failNextUp = true;
    upFailureOutput = std::string(3000, 'x') + "\nERROR: failed to solve: dockerfile parse error\n";
    StackManager::StackFiles rev2;
    rev2.revision = "rev-2";
    rev2.composeYml = "services:\n  hub:\n    image: broken:2\n";
    const auto res2 = manager.apply(rev2);
    EXPECT_TRUE(!res2.ok);
    EXPECT_TRUE(res2.rolledBack);
    EXPECT_TRUE(res2.error.find("docker compose up -d --build failed") != std::string::npos);
    EXPECT_TRUE(res2.error.find("dockerfile parse error") != std::string::npos);
    EXPECT_TRUE(res2.error.size() < 2200);
    upFailureOutput.clear();

    EXPECT_TRUE(readFile(manager.getStackDir() / "compose.yml").find("test:1") != std::string::npos);

    // Default Hub stack builds locally from source
    const auto hubDefault = StackManager::buildDefaultHubStack("production");
    const auto hubDefault2 = StackManager::buildDefaultHubStack("production");
    EXPECT_TRUE(hubDefault.envFile.find("HUB_SECRET_KEY=") != std::string::npos);
    EXPECT_TRUE(hubDefault.envFile.find("NODE_AUTH_TOKEN=") != std::string::npos);
    EXPECT_TRUE(hubDefault.envFile.find("change_this_later") == std::string::npos);
    EXPECT_TRUE(hubDefault.composeYml.find("HUB_SECRET_KEY: ${HUB_SECRET_KEY:-}") != std::string::npos);
    EXPECT_TRUE(hubDefault.composeYml.find("NODE_AUTH_TOKEN: ${NODE_AUTH_TOKEN:-}") != std::string::npos);
    EXPECT_TRUE(hubDefault.envFile != hubDefault2.envFile);
    EXPECT_EQ(hubDefault.sourceUrl, std::string(StackManager::kDefaultSourceUrl));
    EXPECT_TRUE(hubDefault.composeYml.find("image: caddy:latest") != std::string::npos);
    EXPECT_TRUE(hubDefault.composeYml.find("context: ${RUECKGRAT_SRC_DIR}/rueckgrat/hub") != std::string::npos);
    EXPECT_TRUE(hubDefault.composeYml.find("${RUECKGRAT_SRC_DIR}/characters:/hub/characters:ro") != std::string::npos);
    EXPECT_TRUE(hubDefault.extraFiles.count("config/infrastructure.json") == 1);
    EXPECT_TRUE(hubDefault.extraFiles.count("caddy/Caddyfile") == 1);
    EXPECT_TRUE(hubDefault.extraFiles.count("caddy/certs/rueckgrat-caddy.cert") == 1);
    EXPECT_TRUE(hubDefault.extraFiles.count("caddy/certs/rueckgrat-caddy.key") == 1);
    EXPECT_TRUE(hubDefault.extraFiles.at("caddy/certs/rueckgrat-caddy.cert").find("BEGIN CERTIFICATE") != std::string::npos);
    EXPECT_EQ(StackManager::buildDefaultHubStack("staging", "/srv/Rueckgrat").sourceUrl, "/srv/Rueckgrat");

    // Local source directory -> RUECKGRAT_SRC_DIR in .env
    TempDir localSrc("rg_src");
    makeFakeCheckout(localSrc.path());
    TempDir tmpLocal("rg_stack_local");
    StackManager localManager(tmpLocal.path(), runner);
    const auto localRes = localManager.apply(StackManager::buildDefaultHubStack("production", localSrc.path().string()));
    EXPECT_TRUE(localRes.ok);
    const std::string localEnv = readFile(localManager.getStackDir() / ".env");
    const std::string canonicalSrc = std::filesystem::weakly_canonical(localSrc.path()).string();
    EXPECT_TRUE(localEnv.find("RUECKGRAT_SRC_DIR=\"" + canonicalSrc + "\"") != std::string::npos);
    EXPECT_TRUE(std::filesystem::exists(localManager.getStackDir() / "config/infrastructure.json"));
    EXPECT_TRUE(std::filesystem::exists(localManager.getStackDir() / "caddy/Caddyfile"));
    const auto keyPath = localManager.getStackDir() / "caddy/certs/rueckgrat-caddy.key";
    EXPECT_TRUE(std::filesystem::exists(keyPath));
    EXPECT_TRUE((std::filesystem::status(keyPath).permissions() & std::filesystem::perms::mask) == (std::filesystem::perms::owner_read | std::filesystem::perms::owner_write));

    // Invalid local source path is rejected before docker is called
    const size_t callsBefore = runner.getInvocations().size();
    auto badLocal = StackManager::buildDefaultHubStack("production", (tmpLocal.path() / "does-not-exist").string());
    const auto badLocalRes = localManager.apply(badLocal);
    EXPECT_TRUE(!badLocalRes.ok);
    EXPECT_TRUE(badLocalRes.error.find("not a directory") != std::string::npos);
    EXPECT_EQ(runner.getInvocations().size(), callsBefore);

    // Tarball source served over HTTP
    TempDir tarRoot("rg_tar");
    makeFakeCheckout(tarRoot.path() / "Rueckgrat-develop");
    const auto archive = tarRoot.path() / "develop.tar.gz";
    const auto tarCreate = realRunner.run(
        {"tar", "-czf", archive.string(), "-C", tarRoot.path().string(), "Rueckgrat-develop"});
    EXPECT_EQ(tarCreate.exitCode, 0);
    const std::string archiveBytes = readFile(archive);

    httplib::Server fileServer;
    fileServer.Get("/develop.tar.gz", [&](const httplib::Request&, httplib::Response& res) {
        res.set_content(archiveBytes, "application/gzip");
    });
    const int filePort = fileServer.bind_to_any_port("127.0.0.1");
    EXPECT_TRUE(filePort > 0);
    std::thread fileThread([&]() { fileServer.listen_after_bind(); });
    const std::string archiveUrl = "http://127.0.0.1:" + std::to_string(filePort) + "/develop.tar.gz";

    TempDir tmpTar("rg_stack_tar");
    StackManager tarManager(tmpTar.path(), runner);
    auto tarStack = StackManager::buildDefaultHubStack("production", archiveUrl);
    tarStack.sourceSha256 = SelfUpdater::computeFileSha256(archive);
    const auto tarRes = tarManager.apply(tarStack);
    EXPECT_TRUE(tarRes.ok);
    const auto extracted = tmpTar.path() / "src" / "bootstrap-1";
    EXPECT_TRUE(std::filesystem::exists(extracted / "rueckgrat/hub/Dockerfile"));
    EXPECT_TRUE(std::filesystem::exists(extracted / "characters/assistant.json"));
    EXPECT_TRUE(readFile(tarManager.getStackDir() / ".env").find(
        "RUECKGRAT_SRC_DIR=\"" + extracted.string() + "\"") != std::string::npos);

    // Wrong SHA-256 is rejected and leaves the running stack untouched
    auto badSha = StackManager::buildDefaultHubStack("production", archiveUrl);
    badSha.revision = "bootstrap-2";
    badSha.sourceSha256 = std::string(64, '0');
    const auto badShaRes = tarManager.apply(badSha);
    EXPECT_TRUE(!badShaRes.ok);
    EXPECT_TRUE(badShaRes.error.find("SHA-256 mismatch") != std::string::npos);
    EXPECT_TRUE(!std::filesystem::exists(tmpTar.path() / "src" / "bootstrap-2"));

    fileServer.stop();
    fileThread.join();

    for (const auto& call : runner.getInvocations()) {
        EXPECT_TRUE(!containsArg(call, "pull"));
    }

    // Direct apply reports deploy progress (done, with the compose output in the log tail)
    {
        const auto progress = tarManager.getDeployProgress();
        EXPECT_EQ(progress.state, std::string("failed"));
        EXPECT_EQ(progress.targetRevision, std::string("bootstrap-2"));
        EXPECT_TRUE(progress.error.find("SHA-256 mismatch") != std::string::npos);
        EXPECT_TRUE(progress.startedAt > 0);
        const auto json = progress.toJson();
        EXPECT_EQ(json["state"], "failed");
        EXPECT_TRUE(json["log_tail"].is_array());
    }
    EXPECT_TRUE(!tarManager.isDeployActive());

    // Background deploy: requestApply returns while the build runs, heartbeats can read live progress,
    // the same revision is not queued twice, and a newer revision arriving mid-build is applied next.
    {
        TempDir tmpBg("rg_stack_bg");
        std::atomic<int> activeUps{0};
        std::atomic<int> maxActiveUps{0};
        std::atomic<int> upCount{0};
        std::atomic<bool> failUps{false};
        MockCommandRunner bgRunner([&](const std::vector<std::string>& args, const std::filesystem::path&) {
            if (containsArg(args, "up")) {
                const int active = ++activeUps;
                maxActiveUps = std::max(maxActiveUps.load(), active);
                ++upCount;
                std::this_thread::sleep_for(std::chrono::milliseconds(600));
                --activeUps;
                if (failUps.load()) {
                    return CommandRunner::Result{1, "ERROR: simulated background build failure\n"};
                }
                return CommandRunner::Result{0, "\033[32m#1 building\033[0m\n Container bg Started\n"};
            }
            return CommandRunner::Result{0, "{}"};
        });
        StackManager bgManager(tmpBg.path(), bgRunner);
        std::mutex appliedMutex;
        std::vector<std::string> applied;
        bgManager.setAppliedRevisionCallback([&](const std::string& revision) {
            std::lock_guard<std::mutex> lock(appliedMutex);
            applied.push_back(revision);
        });

        auto waitForApplied = [&](size_t count) {
            for (int i = 0; i < 200; ++i) {
                {
                    std::lock_guard<std::mutex> lock(appliedMutex);
                    if (applied.size() >= count) {
                        return true;
                    }
                }
                std::this_thread::sleep_for(std::chrono::milliseconds(50));
            }
            return false;
        };

        StackManager::StackFiles bg1;
        bg1.revision = "rev-bg-1";
        bg1.composeYml = "services:\n  bg:\n    image: test:bg\n";
        const auto requestStart = std::chrono::steady_clock::now();
        bgManager.requestApply(bg1);
        const auto requestMs = std::chrono::duration_cast<std::chrono::milliseconds>(
            std::chrono::steady_clock::now() - requestStart).count();
        EXPECT_TRUE(requestMs < 300);
        EXPECT_TRUE(bgManager.isDeployActive());

        // Same revision again while queued/running is ignored
        bgManager.requestApply(bg1);

        // Live progress while building
        bool sawBuilding = false;
        for (int i = 0; i < 100 && !sawBuilding; ++i) {
            sawBuilding = bgManager.getDeployProgress().state == "building";
            std::this_thread::sleep_for(std::chrono::milliseconds(20));
        }
        EXPECT_TRUE(sawBuilding);

        // Newer revision arrives mid-build
        StackManager::StackFiles bg2 = bg1;
        bg2.revision = "rev-bg-2";
        bgManager.requestApply(bg2);

        EXPECT_TRUE(waitForApplied(2));
        {
            std::lock_guard<std::mutex> lock(appliedMutex);
            EXPECT_EQ(applied.size(), 2u);
            if (applied.size() == 2) {
                EXPECT_EQ(applied[0], std::string("rev-bg-1"));
                EXPECT_EQ(applied[1], std::string("rev-bg-2"));
            }
        }
        EXPECT_EQ(upCount.load(), 2);
        EXPECT_EQ(maxActiveUps.load(), 1);

        const auto done = bgManager.getDeployProgress();
        EXPECT_EQ(done.state, std::string("done"));
        EXPECT_EQ(done.targetRevision, std::string("rev-bg-2"));
        EXPECT_TRUE(!bgManager.isDeployActive());
        bool sawStarted = false;
        for (const auto& line : done.logTail) {
            EXPECT_TRUE(line.find("\033") == std::string::npos);
            sawStarted = sawStarted || line.find("Container bg Started") != std::string::npos;
        }
        EXPECT_TRUE(sawStarted);

        // A failed background deploy ends in state failed with the error
        failUps = true;
        StackManager::StackFiles bg3 = bg1;
        bg3.revision = "rev-bg-3";
        bgManager.requestApply(bg3);
        bool sawFailed = false;
        for (int i = 0; i < 200 && !sawFailed; ++i) {
            sawFailed = bgManager.getDeployProgress().state == "failed";
            std::this_thread::sleep_for(std::chrono::milliseconds(20));
        }
        EXPECT_TRUE(sawFailed);
        const auto failed = bgManager.getDeployProgress();
        EXPECT_EQ(failed.targetRevision, std::string("rev-bg-3"));
        EXPECT_TRUE(failed.error.find("simulated background build failure") != std::string::npos);
        EXPECT_TRUE(failed.logTail.size() <= 25);
        std::lock_guard<std::mutex> lock(appliedMutex);
        EXPECT_EQ(applied.size(), 2u);
    }


    // Model downloads: custom modelsDir, skipping existing files, atomic .part rename,
    // HF auth via 0600 temp curl config (removed after apply, never in argv),
    // downloading_models progress state, and path traversal rejection.
    {
        TempDir dir("rg_stack_models");
        const auto modelsDir = dir.path() / "custom_models";
        const auto existingTarget = modelsDir / "llm" / "already.gguf";
        std::filesystem::create_directories(existingTarget.parent_path());
        {
            std::ofstream out(existingTarget, std::ios::binary);
            out << "existing-model-bytes";
        }

        bool sawDownloadingModelsState = false;
        bool sawHfConfigWith0600 = false;
        bool sawNonHfWithoutConfig = false;
        bool tokenLeakedInArgv = false;
        std::filesystem::path observedConfigPath;
        int curlCallCount = 0;

        StackManager* mgrPtr = nullptr;
        MockCommandRunner runner([&](const std::vector<std::string>& args, const std::filesystem::path&) {
            if (!args.empty() && args[0] == "curl"
                && std::find(args.begin(), args.end(), "-sSLI") != args.end()) {
                // HEAD size probe: answer like a CDN redirect followed by the file response.
                std::string headPath;
                for (size_t i = 0; i + 1 < args.size(); ++i) {
                    if (args[i] == "-o") {
                        headPath = args[i + 1];
                    }
                }
                EXPECT_TRUE(!headPath.empty());
                if (!headPath.empty()) {
                    std::ofstream headOut(headPath, std::ios::binary);
                    headOut << "HTTP/1.1 302 Found\r\nContent-Length: 0\r\nLocation: https://cdn.example.com/x\r\n\r\n"
                               "HTTP/2 200\r\ncontent-length: 1048576\r\n\r\n";
                }
                return CommandRunner::Result{0, ""};
            }
            if (!args.empty() && args[0] == "curl") {
                ++curlCallCount;
                if (mgrPtr != nullptr && mgrPtr->getDeployProgress().state == "downloading_models") {
                    sawDownloadingModelsState = true;
                }
                std::string outPath;
                std::string cfgPath;
                for (size_t i = 0; i < args.size(); ++i) {
                    if (args[i].find("hf_secret_test_token_123") != std::string::npos) {
                        tokenLeakedInArgv = true;
                    }
                    if (args[i] == "-o" && i + 1 < args.size()) {
                        outPath = args[i + 1];
                    }
                    if (args[i] == "-K" && i + 1 < args.size()) {
                        cfgPath = args[i + 1];
                    }
                }
                EXPECT_TRUE(!outPath.empty());
                EXPECT_TRUE(outPath.size() > 5 && outPath.compare(outPath.size() - 5, 5, ".part") == 0);

                if (!cfgPath.empty()) {
                    observedConfigPath = cfgPath;
                    struct stat st {};
                    if (::stat(cfgPath.c_str(), &st) == 0 && (st.st_mode & 0777) == 0600) {
                        std::ifstream in(cfgPath);
                        std::string content((std::istreambuf_iterator<char>(in)), std::istreambuf_iterator<char>());
                        if (content.find("Authorization: Bearer hf_secret_test_token_123") != std::string::npos) {
                            sawHfConfigWith0600 = true;
                        }
                    }
                } else {
                    sawNonHfWithoutConfig = true;
                }

                std::ofstream partOut(outPath, std::ios::binary);
                partOut << "downloaded-model-payload";
                return CommandRunner::Result{0, ""};
            }
            return CommandRunner::Result{0, "ok"};
        });

        StackManager manager(dir.path(), runner);
        mgrPtr = &manager;

        StackManager::StackFiles files;
        files.revision = "rev-models-1";
        files.composeYml = "services:\n  node:\n    image: busybox\n";
        files.modelsDir = modelsDir.string();
        files.hfToken = "hf_secret_test_token_123";
        files.modelDownloads = {
            {"existing-model", "https://huggingface.co/org/repo/resolve/main/already.gguf", "llm/already.gguf", true},
            {"gated-model", "https://huggingface.co/org/repo/resolve/main/gated.gguf", "llm/gated.gguf", true},
            {"public-model", "https://example.com/models/weights.bin", "other/sub/weights.bin", false},
        };

        const auto applyRes = manager.apply(files);
        EXPECT_TRUE(applyRes.ok);
        EXPECT_EQ(curlCallCount, 2);
        EXPECT_TRUE(sawDownloadingModelsState);
        EXPECT_TRUE(sawHfConfigWith0600);
        EXPECT_TRUE(sawNonHfWithoutConfig);
        EXPECT_TRUE(!tokenLeakedInArgv);
        EXPECT_TRUE(!observedConfigPath.empty());
        EXPECT_TRUE(!std::filesystem::exists(observedConfigPath));

        // Final files exist and .part files are renamed away
        const auto gatedFinal = modelsDir / "llm" / "gated.gguf";
        const auto publicFinal = modelsDir / "other" / "sub" / "weights.bin";
        EXPECT_TRUE(std::filesystem::exists(gatedFinal));
        EXPECT_TRUE(!std::filesystem::exists(gatedFinal.string() + ".part"));
        EXPECT_TRUE(std::filesystem::exists(publicFinal));
        EXPECT_TRUE(!std::filesystem::exists(publicFinal.string() + ".part"));

        // Reject path traversal in relPath and relative modelsDir before invoking curl
        const int callsBeforeReject = curlCallCount;
        StackManager::StackFiles badRel = files;
        badRel.revision = "rev-models-bad-rel";
        badRel.modelDownloads = {
            {"evil", "https://example.com/x.gguf", "../escape.gguf", false},
        };
        const auto badRelRes = manager.apply(badRel);
        EXPECT_TRUE(!badRelRes.ok);
        EXPECT_EQ(curlCallCount, callsBeforeReject);

        StackManager::StackFiles badDir = files;
        badDir.revision = "rev-models-bad-dir";
        badDir.modelsDir = "relative/models";
        badDir.modelDownloads = {
            {"ok-model", "https://example.com/x.gguf", "llm/x.gguf", false},
        };
        const auto badDirRes = manager.apply(badDir);
        EXPECT_TRUE(!badDirRes.ok);
        EXPECT_EQ(curlCallCount, callsBeforeReject);

        // Heartbeat response parses models_dir, hf_token, and model_downloads
        const std::string hbJson = R"({
            "desired_stack": {
                "revision": "rev-9",
                "compose_yml": "services: {}\n",
                "env_file": "HOST_MODELS_DIR=/mnt/models\n",
                "models_dir": "/mnt/models",
                "hf_token": "hf_abc",
                "model_downloads": [
                    {"model_id": "m1", "url": "https://huggingface.co/a/b.gguf", "rel_path": "llm/b.gguf", "use_hf_auth": true}
                ]
            }
        })";
        const auto parsed = HubClient::parseHeartbeatResponse(hbJson, 200);
        EXPECT_TRUE(parsed.ok);
        EXPECT_TRUE(parsed.desiredStack.has_value());
        if (parsed.desiredStack.has_value()) {
            EXPECT_EQ(parsed.desiredStack->modelsDir, std::string("/mnt/models"));
            EXPECT_EQ(parsed.desiredStack->hfToken, std::string("hf_abc"));
            EXPECT_EQ(parsed.desiredStack->modelDownloads.size(), 1u);
            if (parsed.desiredStack->modelDownloads.size() == 1u) {
                EXPECT_EQ(parsed.desiredStack->modelDownloads[0].modelId, std::string("m1"));
                EXPECT_EQ(parsed.desiredStack->modelDownloads[0].relPath, std::string("llm/b.gguf"));
                EXPECT_TRUE(parsed.desiredStack->modelDownloads[0].useHfAuth);
            }
        }
    }

    // --- Cancel deploy tests ---
    {
        // 1. Real CommandRunner::CancelHandle kills a running process group quickly
        const CommandRunner realCmdRunner;
        CommandRunner::CancelHandle handle;
        const auto t0 = std::chrono::steady_clock::now();
        std::thread killer([&]() {
            std::this_thread::sleep_for(std::chrono::milliseconds(150));
            handle.cancel();
        });
        const auto res = realCmdRunner.runStreaming(
            {"sh", "-c", "echo started; sleep 30"}, {}, {}, &handle);
        killer.join();
        const auto elapsedMs = std::chrono::duration_cast<std::chrono::milliseconds>(
            std::chrono::steady_clock::now() - t0).count();
        EXPECT_TRUE(res.canceled);
        EXPECT_TRUE(elapsedMs < 3000);
        EXPECT_TRUE(res.output.find("started") != std::string::npos);

        // 2. StackManager::cancel() stops an in-flight deploy, preserves log_tail,
        //    refuses re-applying the same revision, and allows a newer revision.
        class CancelTestRunner : public CommandRunner {
        public:
            std::atomic<bool> blockNext{true};
            std::atomic<int> composeCalls{0};
            CommandRunner real;

            Result runStreaming(const std::vector<std::string>& args,
                                const std::filesystem::path& workingDir,
                                const OutputCallback& onOutput,
                                CancelHandle* cancelHandle = nullptr) const override {
                if (!args.empty() && args[0] == "docker") {
                    const_cast<CancelTestRunner*>(this)->composeCalls.fetch_add(1);
                    if (const_cast<CancelTestRunner*>(this)->blockNext.exchange(false)) {
                        return real.runStreaming(
                            {"sh", "-c", "echo building-layer-1; sleep 30"},
                            workingDir,
                            onOutput,
                            cancelHandle);
                    }
                    if (onOutput) {
                        onOutput("Container ok Started\n");
                    }
                    return {0, "Container ok Started\n", false};
                }
                return {0, {}, false};
            }
        };

        TempDir cancelTmp("rg_stack_cancel");
        CancelTestRunner cancelRunner;
        StackManager cancelMgr(cancelTmp.path(), cancelRunner);
        std::string appliedRev;
        cancelMgr.setAppliedRevisionCallback([&](const std::string& rev) { appliedRev = rev; });

        StackManager::StackFiles rev5;
        rev5.revision = "rev-5";
        rev5.composeYml = "services:\n  app:\n    image: test:5\n";
        cancelMgr.requestApply(rev5);

        // Wait until the blocking command has started
        for (int i = 0; i < 60 && cancelRunner.composeCalls.load() == 0; ++i) {
            std::this_thread::sleep_for(std::chrono::milliseconds(50));
        }
        EXPECT_EQ(cancelRunner.composeCalls.load(), 1);
        std::this_thread::sleep_for(std::chrono::milliseconds(100));

        EXPECT_TRUE(cancelMgr.cancel(5));

        for (int i = 0; i < 60 && cancelMgr.isDeployActive(); ++i) {
            std::this_thread::sleep_for(std::chrono::milliseconds(50));
        }
        EXPECT_TRUE(!cancelMgr.isDeployActive());
        const auto progCanceled = cancelMgr.getDeployProgress();
        EXPECT_EQ(progCanceled.state, std::string("canceled"));
        EXPECT_EQ(progCanceled.message, std::string("Canceled by user"));
        EXPECT_TRUE(progCanceled.error.empty());
        EXPECT_EQ(cancelMgr.getCanceledRevision(), 5);
        EXPECT_TRUE(appliedRev.empty());

        bool sawLog = false;
        for (const auto& line : progCanceled.logTail) {
            if (line.find("building-layer-1") != std::string::npos) {
                sawLog = true;
            }
        }
        EXPECT_TRUE(sawLog);

        // Re-requesting rev-5 must be ignored
        cancelMgr.requestApply(rev5);
        std::this_thread::sleep_for(std::chrono::milliseconds(150));
        EXPECT_EQ(cancelRunner.composeCalls.load(), 1);
        EXPECT_EQ(cancelMgr.getDeployProgress().state, std::string("canceled"));

        // Requesting rev-6 must run normally
        StackManager::StackFiles rev6;
        rev6.revision = "rev-6";
        rev6.composeYml = "services:\n  app:\n    image: test:6\n";
        cancelMgr.requestApply(rev6);
        for (int i = 0; i < 60 && cancelMgr.getDeployProgress().state != "done"; ++i) {
            std::this_thread::sleep_for(std::chrono::milliseconds(50));
        }
        EXPECT_EQ(cancelMgr.getDeployProgress().state, std::string("done"));
        EXPECT_EQ(appliedRev, std::string("rev-6"));

        // 3. HubClient::parseHeartbeatResponse parses cancel_revision
        const auto parsedCancel = HubClient::parseHeartbeatResponse(
            R"({"ok": true, "cancel_revision": 7})", 200);
        EXPECT_TRUE(parsedCancel.ok);
        EXPECT_EQ(parsedCancel.cancelRevision, 7);
        EXPECT_TRUE(!parsedCancel.desiredStack.has_value());
    }

    // #332 Host AMD video/render GID injection for rootless container GPU access
    {
        const std::string baseEnv = "TORCH_BACKEND=rocm\nNODE_PORT=8001\n";
        const std::string withGids = StackManager::withHostAmdGidsEnv(baseEnv, 44u, 992u);
        EXPECT_TRUE(withGids.find("HOST_AMD_VIDEO=44\n") != std::string::npos);
        EXPECT_TRUE(withGids.find("HOST_AMD_RENDER=992\n") != std::string::npos);

        // Does not overwrite already-specified host GIDs
        const std::string presetEnv = "HOST_AMD_VIDEO=27\nHOST_AMD_RENDER=109\n";
        const std::string preserved = StackManager::withHostAmdGidsEnv(presetEnv, 44u, 992u);
        EXPECT_EQ(preserved, presetEnv);
    }

    // Host Docker socket GID injection for hub containers
    {
        const std::string env = StackManager::withHostDockerGidEnv("HUB_PORT=14223\n", 989);
        EXPECT_TRUE(env.find("HOST_DOCKER_GID=989\n") != std::string::npos);

        const std::string preserved = StackManager::withHostDockerGidEnv("HOST_DOCKER_GID=123\n", 989);
        EXPECT_EQ(preserved, std::string("HOST_DOCKER_GID=123\n"));

        const std::string empty = StackManager::withHostDockerGidEnv("HUB_PORT=14223\n", std::nullopt);
        EXPECT_EQ(empty, std::string("HUB_PORT=14223\n"));

        const auto hubStack = StackManager::buildDefaultHubStack("production");
        EXPECT_TRUE(hubStack.composeYml.find("HOST_DOCKER_GID") != std::string::npos);
        EXPECT_TRUE(hubStack.extraFiles.at("caddy/Caddyfile").find("default_sni rueckgrat.hub") != std::string::npos);
    }

    // composeHasServices: empty vs non-empty services blocks
    {
        EXPECT_TRUE(!StackManager::composeHasServices("services:\n  {}\n"));
        EXPECT_TRUE(!StackManager::composeHasServices("services: {}\n"));
        EXPECT_TRUE(!StackManager::composeHasServices("services:{ }\n"));
        EXPECT_TRUE(!StackManager::composeHasServices("services:\n"));
        EXPECT_TRUE(!StackManager::composeHasServices("services:\n  # nothing assigned\n\n"));
        EXPECT_TRUE(!StackManager::composeHasServices("services:  # none\n  {}\n"));
        EXPECT_TRUE(!StackManager::composeHasServices("services: null\n"));
        EXPECT_TRUE(!StackManager::composeHasServices(""));
        EXPECT_TRUE(!StackManager::composeHasServices(
            "services:\n  {}\n\nvolumes:\n  node_images:\n"));
        EXPECT_TRUE(!StackManager::composeHasServices("name: stack\nvolumes:\n  data:\n"));

        EXPECT_TRUE(StackManager::composeHasServices("services:\n  hub:\n    image: test:1\n"));
        EXPECT_TRUE(StackManager::composeHasServices("services:\n  {}\n  node:\n    image: test:1\n"));
        EXPECT_TRUE(StackManager::composeHasServices("services: {node: {image: test:1}}\n"));
        EXPECT_TRUE(StackManager::composeHasServices(
            "services:  # assigned\n  node:\n    image: test:1\nvolumes:\n  node_images:\n"));
        EXPECT_TRUE(StackManager::composeHasServices(
            StackManager::buildDefaultHubStack("production").composeYml));
    }

    // Empty stack deploys: a node without assigned services gets "services:\n  {}\n" and must deploy
    // cleanly instead of failing docker compose up with "no service selected".
    {
        struct Call {
            std::vector<std::string> args;
            std::filesystem::path wd;
            std::string composeYml;
        };
        std::vector<Call> calls;
        bool failNextDown = false;
        MockCommandRunner emptyRunner([&](const std::vector<std::string>& args, const std::filesystem::path& wd) {
            std::string composeYml;
            for (size_t i = 0; i + 1 < args.size(); ++i) {
                if (args[i] == "-f") {
                    composeYml = readFile(args[i + 1]);
                }
            }
            calls.push_back({args, wd, composeYml});
            if (containsArg(args, "up") && composeYml.find("image:") == std::string::npos) {
                return CommandRunner::Result{1, "no service selected\n"};
            }
            if (failNextDown && containsArg(args, "down")) {
                failNextDown = false;
                return CommandRunner::Result{1, "simulated compose down failure\n"};
            }
            return CommandRunner::Result{0, "ok\n"};
        });
        const auto countCalls = [&](const std::string& command, size_t from) {
            size_t count = 0;
            for (size_t i = from; i < calls.size(); ++i) {
                count += containsArg(calls[i].args, command) ? 1 : 0;
            }
            return count;
        };
        const std::string emptyCompose = "services:\n  {}\n";

        // 1. Empty stack onto a fresh node: succeeds without docker compose up
        TempDir tmpEmpty("rg_stack_empty");
        StackManager emptyManager(tmpEmpty.path(), emptyRunner);
        StackManager::StackFiles empty1;
        empty1.revision = "rev-empty-1";
        empty1.composeYml = emptyCompose;
        size_t before = calls.size();
        const auto emptyRes1 = emptyManager.apply(empty1);
        EXPECT_TRUE(emptyRes1.ok);
        EXPECT_TRUE(!emptyRes1.rolledBack);
        EXPECT_TRUE(emptyRes1.output.find("No services assigned") != std::string::npos);
        EXPECT_EQ(countCalls("up", before), size_t{0});
        EXPECT_EQ(countCalls("down", before), size_t{0});
        EXPECT_EQ(readFile(emptyManager.getStackDir() / "compose.yml"), emptyCompose);
        EXPECT_EQ(emptyManager.getDeployProgress().state, std::string("done"));

        // Status of an empty stack is empty and does not run docker compose ps
        before = calls.size();
        EXPECT_EQ(emptyManager.getContainerStatuses().size(), size_t{0});
        EXPECT_EQ(countCalls("ps", before), size_t{0});

        // 2. Empty stack again onto the already empty node: succeeds, nothing to stop
        StackManager::StackFiles empty2 = empty1;
        empty2.revision = "rev-empty-2";
        before = calls.size();
        const auto emptyRes2 = emptyManager.apply(empty2);
        EXPECT_TRUE(emptyRes2.ok);
        EXPECT_TRUE(!emptyRes2.rolledBack);
        EXPECT_EQ(countCalls("up", before), size_t{0});
        EXPECT_EQ(countCalls("down", before), size_t{0});

        // 3. Non-empty stack, then empty stack: previous containers are stopped with
        //    down --remove-orphans against stack/compose.yml (project "stack") before the swap
        StackManager::StackFiles full;
        full.revision = "rev-full-3";
        full.composeYml = "services:\n  node:\n    image: test:node\n";
        EXPECT_TRUE(emptyManager.apply(full).ok);

        StackManager::StackFiles empty4 = empty1;
        empty4.revision = "rev-empty-4";
        before = calls.size();
        const auto emptyRes4 = emptyManager.apply(empty4);
        EXPECT_TRUE(emptyRes4.ok);
        EXPECT_TRUE(!emptyRes4.rolledBack);
        EXPECT_TRUE(emptyRes4.output.find("stopped the previous stack") != std::string::npos);
        EXPECT_EQ(countCalls("up", before), size_t{0});
        EXPECT_EQ(countCalls("down", before), size_t{1});
        for (size_t i = before; i < calls.size(); ++i) {
            if (!containsArg(calls[i].args, "down")) {
                continue;
            }
            EXPECT_TRUE(containsArg(calls[i].args, "--remove-orphans"));
            EXPECT_TRUE(containsArg(calls[i].args, (emptyManager.getStackDir() / "compose.yml").string()));
            EXPECT_TRUE(!containsArg(calls[i].args, (emptyManager.getPrevStackDir() / "compose.yml").string()));
            EXPECT_EQ(calls[i].wd, emptyManager.getStackDir());
            EXPECT_TRUE(calls[i].composeYml.find("test:node") != std::string::npos);
        }
        EXPECT_EQ(readFile(emptyManager.getStackDir() / "compose.yml"), emptyCompose);
        EXPECT_TRUE(readFile(emptyManager.getPrevStackDir() / "compose.yml").find("test:node") != std::string::npos);

        // 4. Empty stack after that empty stack: previous was empty too, so no down and no error
        StackManager::StackFiles empty5 = empty1;
        empty5.revision = "rev-empty-5";
        before = calls.size();
        const auto emptyRes5 = emptyManager.apply(empty5);
        EXPECT_TRUE(emptyRes5.ok);
        EXPECT_EQ(countCalls("up", before), size_t{0});
        EXPECT_EQ(countCalls("down", before), size_t{0});

        // 5. Services assigned again after an empty stack: normal up, no down
        StackManager::StackFiles full6;
        full6.revision = "rev-full-6";
        full6.composeYml = "services:\n  node:\n    image: test:node6\n";
        before = calls.size();
        EXPECT_TRUE(emptyManager.apply(full6).ok);
        EXPECT_EQ(countCalls("up", before), size_t{1});
        EXPECT_EQ(countCalls("down", before), size_t{0});

        // 6. down fails: the empty deploy fails, the previous stack stays active and is restarted
        failNextDown = true;
        StackManager::StackFiles empty7 = empty1;
        empty7.revision = "rev-empty-7";
        before = calls.size();
        const auto emptyRes7 = emptyManager.apply(empty7);
        EXPECT_TRUE(!emptyRes7.ok);
        EXPECT_TRUE(emptyRes7.rolledBack);
        EXPECT_TRUE(emptyRes7.error.find("docker compose down --remove-orphans failed") != std::string::npos);
        EXPECT_TRUE(emptyRes7.error.find("simulated compose down failure") != std::string::npos);
        EXPECT_EQ(countCalls("down", before), size_t{1});
        EXPECT_EQ(countCalls("up", before), size_t{1});
        EXPECT_TRUE(readFile(emptyManager.getStackDir() / "compose.yml").find("test:node6") != std::string::npos);
    }

    // Model download status names the file being downloaded (shards of one model share the
    // model id), and overall progress counts later files that are still to download.
    {
        TempDir dir("rg_stack_model_names");
        const auto modelsDir = dir.path() / "models";

        StackManager* mgrPtr = nullptr;
        std::vector<std::string> startMessages;
        std::vector<std::string> liveMessages;
        std::vector<uint64_t> liveTotals;
        StackManager::StackFiles files;
        files.revision = "rev-model-names-1";
        files.composeYml = "services:\n  node:\n    image: busybox\n";
        files.modelsDir = modelsDir.string();
        files.modelDownloads = {
            {"QwenTest", "https://example.com/QwenTest-00001-of-00002.gguf", "llm/QwenTest-00001-of-00002.gguf", false},
            {"QwenTest", "https://example.com/QwenTest-00002-of-00002.gguf", "llm/QwenTest-00002-of-00002.gguf", false},
            {"public-model", "https://example.com/models/weights.bin", "other/weights.bin", false},
        };

        MockCommandRunner runner([&](const std::vector<std::string>& args, const std::filesystem::path&) {
            if (args.empty() || args[0] != "curl") {
                return CommandRunner::Result{0, "ok"};
            }
            const bool isHead = std::find(args.begin(), args.end(), "-sSLI") != args.end();
            std::string outPath;
            for (size_t i = 0; i + 1 < args.size(); ++i) {
                if (args[i] == "-o") {
                    outPath = args[i + 1];
                }
            }
            if (outPath.empty()) {
                return CommandRunner::Result{1, "no output path"};
            }
            // First shard 1000 bytes, second shard 3000 bytes, weights.bin 4000 bytes.
            const std::string url = args.back();
            const std::string size = url.find("00001") != std::string::npos ? "1000"
                                   : url.find("00002") != std::string::npos ? "3000" : "4000";
            if (isHead) {
                std::ofstream out(outPath, std::ios::binary);
                out << "HTTP/2 200\r\ncontent-length: " << size << "\r\n\r\n";
                return CommandRunner::Result{0, ""};
            }
            if (mgrPtr != nullptr) {
                startMessages.push_back(mgrPtr->getDeployProgress().message);
            }
            {
                std::ofstream out(outPath, std::ios::binary);
                out << std::string(static_cast<size_t>(std::stoul(size) / 2), 'x');
            }
            // Give the progress poller (every 500 ms) time to report live progress.
            std::this_thread::sleep_for(std::chrono::milliseconds(1300));
            if (mgrPtr != nullptr) {
                const auto progress = mgrPtr->getDeployProgress();
                liveMessages.push_back(progress.message);
                liveTotals.push_back(progress.progressTotalBytes);
            }
            {
                std::ofstream out(outPath, std::ios::binary);
                out << std::string(static_cast<size_t>(std::stoul(size)), 'x');
            }
            return CommandRunner::Result{0, ""};
        });

        StackManager manager(dir.path(), runner);
        mgrPtr = &manager;
        const auto applyRes = manager.apply(files);
        EXPECT_TRUE(applyRes.ok);
        EXPECT_EQ(startMessages.size(), 3u);
        EXPECT_EQ(liveMessages.size(), 3u);
        if (startMessages.size() == 3 && liveMessages.size() == 3) {
            EXPECT_EQ(startMessages[0], std::string("Downloading QwenTest-00001-of-00002.gguf (1/3)..."));
            EXPECT_EQ(startMessages[1], std::string("Downloading QwenTest-00002-of-00002.gguf (2/3)..."));
            EXPECT_EQ(startMessages[2], std::string("Downloading public-model weights.bin (3/3)..."));
            EXPECT_TRUE(liveMessages[0].find("Downloading QwenTest-00001-of-00002.gguf (1/3): ") == 0);
            EXPECT_TRUE(liveMessages[1].find("Downloading QwenTest-00002-of-00002.gguf (2/3): ") == 0);
            EXPECT_TRUE(liveMessages[2].find("Downloading public-model weights.bin (3/3): ") == 0);
            // All three files together: 1000 + 3000 + 4000 bytes.
            EXPECT_EQ(liveTotals[0], uint64_t{8000});
            EXPECT_EQ(liveTotals[1], uint64_t{8000});
            EXPECT_EQ(liveTotals[2], uint64_t{8000});
            EXPECT_TRUE(liveMessages[0].find(" / 7.8 KB ") != std::string::npos);
        }
    }

    // --- Model download progress: header parsing, formatting, JSON fields ---
    {
        // Redirect hops (small Content-Length) are ignored; the final 200 gives the size.
        const std::string redirected =
            "HTTP/1.1 302 Found\r\nContent-Length: 142\r\nLocation: https://cdn-lfs.example.com/x\r\n\r\n"
            "HTTP/2 200 \r\ncontent-type: application/octet-stream\r\nContent-Length: 26306674688\r\n\r\n";
        EXPECT_EQ(StackManager::parseDownloadTotalBytes(redirected), uint64_t{26306674688ULL});

        // Resumed download: the 206 Content-Range total wins over the remaining Content-Length.
        const std::string resumed =
            "HTTP/2 302 \r\ncontent-length: 0\r\nlocation: https://cdn.example.com/x\r\n\r\n"
            "HTTP/2 206 \r\ncontent-length: 500\r\ncontent-range: bytes 500-999/1000\r\n\r\n";
        EXPECT_EQ(StackManager::parseDownloadTotalBytes(resumed), uint64_t{1000});

        // Unknown total: chunked 200 without Content-Length, errors, empty dump, unknown range total.
        EXPECT_EQ(StackManager::parseDownloadTotalBytes("HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n"), uint64_t{0});
        EXPECT_EQ(StackManager::parseDownloadTotalBytes("HTTP/1.1 404 Not Found\r\nContent-Length: 50\r\n\r\n"), uint64_t{0});
        EXPECT_EQ(StackManager::parseDownloadTotalBytes(""), uint64_t{0});
        EXPECT_EQ(StackManager::parseDownloadTotalBytes("HTTP/1.1 206 Partial Content\r\nContent-Range: bytes 0-1/*\r\n\r\n"), uint64_t{0});
        EXPECT_EQ(StackManager::parseDownloadTotalBytes("HTTP/1.1 200 OK\nContent-Length: 12abc\n\n"), uint64_t{0});
        EXPECT_EQ(StackManager::parseDownloadTotalBytes("HTTP/1.1 200 OK\nContent-Length: 4096\n\n"), uint64_t{4096});

        const uint64_t gb = 1024ULL * 1024ULL * 1024ULL;
        EXPECT_EQ(StackManager::formatDownloadProgress(9 * gb, 0, 0.0), std::string("9.0 GB"));
        EXPECT_EQ(StackManager::formatDownloadProgress(9 * gb, 24 * gb + gb / 2, 0.0),
                  std::string("9.0 / 24.5 GB (37%)"));
        const std::string withSpeed = StackManager::formatDownloadProgress(
            9 * gb, 24 * gb + gb / 2, 18.4 * 1024.0 * 1024.0);
        EXPECT_EQ(withSpeed, std::string("9.0 / 24.5 GB (37%) \xC2\xB7 18.4 MB/s \xC2\xB7 ~14m left"));
        // Downloaded more than the reported total is clamped to 100%.
        EXPECT_EQ(StackManager::formatDownloadProgress(2000, 1000, 0.0), std::string("1000 / 1000 B (100%)"));

        StackManager::DeployProgress progress;
        EXPECT_EQ(progress.toJson().at("progress_pct").get<double>(), -1.0);
        EXPECT_EQ(progress.toJson().at("progress_total_bytes").get<uint64_t>(), uint64_t{0});
        progress.progressBytes = 250;
        progress.progressTotalBytes = 1000;
        progress.progressSpeedBps = 50.0;
        const auto progressJson = progress.toJson();
        EXPECT_EQ(progressJson.at("progress_pct").get<double>(), 25.0);
        EXPECT_EQ(progressJson.at("progress_bytes").get<uint64_t>(), uint64_t{250});
        EXPECT_EQ(progressJson.at("progress_speed_bps").get<double>(), 50.0);
    }

    // Bootstrap passes its source on to the Hub, so the cluster install uses the same branch/path
    {
        const auto branchStack = StackManager::buildDefaultHubStack(
            "production", "https://github.com/tanzfisch/Rueckgrat/archive/refs/heads/feature/ai_tools.tar.gz");
        EXPECT_TRUE(branchStack.envFile.find(
            "RUECKGRAT_DEFAULT_SOURCE_URL=\"https://github.com/tanzfisch/Rueckgrat/archive/refs/heads/feature/ai_tools.tar.gz\"\n")
            != std::string::npos);
        EXPECT_TRUE(branchStack.envFile.find("RUECKGRAT_LOCAL_SOURCE_DIR=") == std::string::npos);
        EXPECT_TRUE(branchStack.composeYml.find("RUECKGRAT_DEFAULT_SOURCE_URL: " + std::string(1, '$') + "{RUECKGRAT_DEFAULT_SOURCE_URL:-}")
                    != std::string::npos);
        EXPECT_TRUE(branchStack.composeYml.find("RUECKGRAT_LOCAL_SOURCE_DIR: " + std::string(1, '$') + "{RUECKGRAT_LOCAL_SOURCE_DIR:-}")
                    != std::string::npos);
        const auto defaultStack = StackManager::buildDefaultHubStack("production");
        EXPECT_TRUE(defaultStack.envFile.find("RUECKGRAT_DEFAULT_SOURCE_URL=\"" + std::string(StackManager::kDefaultSourceUrl) + "\"")
                    != std::string::npos);
        const auto pathStack = StackManager::buildDefaultHubStack("production", "/srv/Rueckgrat");
        EXPECT_TRUE(pathStack.envFile.find("RUECKGRAT_LOCAL_SOURCE_DIR=\"/srv/Rueckgrat\"\n") != std::string::npos);
        EXPECT_TRUE(pathStack.envFile.find("RUECKGRAT_DEFAULT_SOURCE_URL=") == std::string::npos);
    }

    // Services bind-mounting files from the stack directory
    {
        const auto hubServices = StackManager::servicesWithStackBindMounts(
            StackManager::buildDefaultHubStack("production").composeYml);
        EXPECT_EQ(hubServices.size(), 2u);
        if (hubServices.size() == 2) {
            EXPECT_EQ(hubServices[0], std::string("caddy"));
            EXPECT_EQ(hubServices[1], std::string("hub"));
        }
        const std::string mixed =
            "services:\n"
            "  llama-server:\n"
            "    volumes:\n"
            "      - " + std::string(1, '$') + "{HOST_MODELS_DIR:-/var/lib/Rueckgrat/models}:/models\n"
            "      - llama_cache:/cache\n"
            "  node:\n"
            "    volumes:\n"
            "      - node_images:/node/images\n"
            "      - ./config:/node/config\n"
            "  quoted:\n"
            "    volumes:\n"
            "      - \"./data:/data\"\n"
            "  longform:\n"
            "    volumes:\n"
            "      - type: bind\n"
            "        source: ./certs\n"
            "        target: /certs\n"
            "  inline:\n"
            "    volumes: [\"models:/m\", \"./conf:/c\"]\n"
            "  plain:\n"
            "    image: x\n"
            "volumes:\n"
            "  ./not-a-service:\n";
        const auto mixedServices = StackManager::servicesWithStackBindMounts(mixed);
        std::string joined;
        for (const auto& name : mixedServices) {
            joined += name + ",";
        }
        EXPECT_EQ(joined, std::string("node,quoted,longform,inline,"));
        EXPECT_TRUE(StackManager::servicesWithStackBindMounts("services:\n  {}\n").empty());
    }

    // Deploying over an existing stack replaces the stack directory: containers bind-mounting files
    // from it (caddy certs, hub/node config) must be recreated so they mount the new directory.
    {
        std::vector<std::vector<std::string>> calls;
        bool failNextRecreate = false;
        MockCommandRunner rotRunner([&](const std::vector<std::string>& args, const std::filesystem::path&) {
            calls.push_back(args);
            if (failNextRecreate && containsArg(args, "--force-recreate")) {
                failNextRecreate = false;
                return CommandRunner::Result{1, "simulated recreate failure\n"};
            }
            return CommandRunner::Result{0, "ok\n"};
        });
        const auto recreatesSince = [&](size_t from) {
            std::vector<std::vector<std::string>> found;
            for (size_t i = from; i < calls.size(); ++i) {
                if (containsArg(calls[i], "--force-recreate")) {
                    found.push_back(calls[i]);
                }
            }
            return found;
        };
        TempDir tmpRot("rg_stack_rotate");
        StackManager rotManager(tmpRot.path(), rotRunner);
        const std::string hubCompose = StackManager::buildDefaultHubStack("production").composeYml;

        // First deploy (bootstrap): nothing to replace, no recreate
        StackManager::StackFiles boot;
        boot.revision = "bootstrap-1";
        boot.composeYml = hubCompose;
        size_t before = calls.size();
        EXPECT_TRUE(rotManager.apply(boot).ok);
        EXPECT_TRUE(recreatesSince(before).empty());

        // Second deploy (cluster install) rotates stack/: caddy and hub are recreated afterwards
        StackManager::StackFiles rev2;
        rev2.revision = "rev-2";
        rev2.composeYml = hubCompose;
        before = calls.size();
        EXPECT_TRUE(rotManager.apply(rev2).ok);
        auto recreates = recreatesSince(before);
        EXPECT_EQ(recreates.size(), 1u);
        if (recreates.size() == 1) {
            const auto& args = recreates[0];
            EXPECT_TRUE(containsArg(args, "--no-deps"));
            EXPECT_TRUE(containsArg(args, (rotManager.getStackDir() / "compose.yml").string()));
            EXPECT_EQ(args[args.size() - 2], std::string("caddy"));
            EXPECT_EQ(args[args.size() - 1], std::string("hub"));
            // recreate runs after the normal up
            size_t upIndex = calls.size();
            size_t recreateIndex = calls.size();
            for (size_t i = before; i < calls.size(); ++i) {
                if (containsArg(calls[i], "--build") && upIndex == calls.size()) {
                    upIndex = i;
                }
                if (containsArg(calls[i], "--force-recreate")) {
                    recreateIndex = i;
                }
            }
            EXPECT_TRUE(upIndex < recreateIndex);
        }

        // A stack without bind mounts from the stack directory (e.g. llama-server) is not recreated
        StackManager::StackFiles llama;
        llama.revision = "rev-3";
        llama.composeYml = "services:\n  llama-server:\n    volumes:\n      - " + std::string(1, '$')
            + "{HOST_MODELS_DIR:-/var/lib/Rueckgrat/models}:/models\n";
        before = calls.size();
        EXPECT_TRUE(rotManager.apply(llama).ok);
        EXPECT_TRUE(recreatesSince(before).empty());

        // Back to the hub stack, then a recreate failure rolls back to it and recreates again
        StackManager::StackFiles rev4;
        rev4.revision = "rev-4";
        rev4.composeYml = hubCompose;
        EXPECT_TRUE(rotManager.apply(rev4).ok);
        failNextRecreate = true;
        StackManager::StackFiles rev5;
        rev5.revision = "rev-5";
        rev5.composeYml = hubCompose + "# rev5\n";
        before = calls.size();
        const auto rev5Res = rotManager.apply(rev5);
        EXPECT_TRUE(!rev5Res.ok);
        EXPECT_TRUE(rev5Res.rolledBack);
        EXPECT_TRUE(rev5Res.error.find("--force-recreate failed") != std::string::npos);
        EXPECT_TRUE(rev5Res.error.find("simulated recreate failure") != std::string::npos);
        EXPECT_EQ(recreatesSince(before).size(), 2u);
        EXPECT_TRUE(readFile(rotManager.getStackDir() / "compose.yml").find("# rev5") == std::string::npos);
    }

    return g_failures == 0 ? 0 : 1;
}
