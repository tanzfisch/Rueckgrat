#include "agent_state.h"
#include "command_runner.h"
#include "hardware_probe.h"
#include "http_server.h"
#include "lan_discovery.h"
#include "node_identity.h"
#include "pairing_manager.h"
#include "self_updater.h"
#include "source_packer.h"
#include "stack_manager.h"
#include "test_helpers.h"

#include <chrono>
#include <filesystem>
#include <fstream>
#include <httplib.h>
#include <nlohmann/json.hpp>
#include <thread>

using namespace rueckgrat::agent;
using namespace rueckgrat::agent::test;

namespace {

void writeTextFile(const std::filesystem::path& path, const std::string& content) {
    std::filesystem::create_directories(path.parent_path());
    std::ofstream out(path, std::ios::binary | std::ios::trunc);
    out << content;
}

void createFakeCheckout(const std::filesystem::path& root) {
    // Included files
    writeTextFile(root / "rueckgrat" / "hub" / "Dockerfile", "FROM python:3.12\n");
    writeTextFile(root / "rueckgrat" / "node" / "Dockerfile", "FROM python:3.12\n");
    writeTextFile(root / "rueckgrat" / "hub" / "app" / "main.py", "print('hello')\n");
    writeTextFile(root / "changelog.md", "# Changelog\n");

    // Excluded directories & files (secrets, caches, build dirs, DBs)
    writeTextFile(root / ".git" / "config", "[core]\n");
    writeTextFile(root / "build" / "artifact.o", "obj");
    writeTextFile(root / "build-release" / "bin", "bin");
    writeTextFile(root / "out" / "output.txt", "out");
    writeTextFile(root / "dist" / "pkg.whl", "whl");
    writeTextFile(root / ".venv" / "bin" / "python", "py");
    writeTextFile(root / "venv" / "bin" / "python", "py");
    writeTextFile(root / "rueckgrat" / "hub" / "__pycache__" / "main.cpython-313.pyc", "pyc");
    writeTextFile(root / "rueckgrat" / "hub" / "stale.pyc", "pyc");
    writeTextFile(root / "node_modules" / "pkg" / "index.js", "js");
    writeTextFile(root / ".pytest_cache" / "README.md", "cache");
    writeTextFile(root / ".mypy_cache" / "data", "cache");
    writeTextFile(root / ".ruff_cache" / "data", "cache");
    writeTextFile(root / ".vscode" / "settings.json", "{}");
    writeTextFile(root / "rueckgrat" / ".env", "SECRET=1\n");
    writeTextFile(root / "rueckgrat" / ".env.local", "SECRET=2\n");
    writeTextFile(root / "my_config.json", "{\"secret\": true}\n");
    writeTextFile(root / "rueckgrat" / "config" / "my_hosts.json", "{\"secret\": true}\n");
    writeTextFile(root / "rueckgrat" / "config" / "infrastructure.json", "{\"hub_secret\": \"x\"}\n");
    writeTextFile(root / "rueckgrat" / "hub" / "chat.db", "sqlite");
    writeTextFile(root / "rueckgrat" / "hub" / "chat.db-wal", "wal");
    writeTextFile(root / "rueckgrat" / "hub" / "chat.db-shm", "shm");
}

void testValidationRejectsInvalidPaths() {
    TempDir tmp("rg_sp_val");
    std::filesystem::path canonical;
    std::string err;
    int status = 0;

    EXPECT_TRUE(!SourcePacker::validateCheckoutPath("", canonical, err, status));
    EXPECT_EQ(status, 400);

    EXPECT_TRUE(!SourcePacker::validateCheckoutPath("relative/path", canonical, err, status));
    EXPECT_EQ(status, 400);

    EXPECT_TRUE(!SourcePacker::validateCheckoutPath(
        (tmp.path() / "does-not-exist").string(), canonical, err, status));
    EXPECT_EQ(status, 404);

    const auto regularFile = tmp.path() / "file.txt";
    writeTextFile(regularFile, "hi");
    EXPECT_TRUE(!SourcePacker::validateCheckoutPath(regularFile.string(), canonical, err, status));
    EXPECT_EQ(status, 400);

    EXPECT_TRUE(!SourcePacker::validateCheckoutPath("/", canonical, err, status));
    EXPECT_EQ(status, 400);

    const auto notCheckout = tmp.path() / "empty_dir";
    std::filesystem::create_directories(notCheckout);
    EXPECT_TRUE(!SourcePacker::validateCheckoutPath(notCheckout.string(), canonical, err, status));
    EXPECT_EQ(status, 400);
}

void testPackExcludesSecretsAndMatchesStripComponents() {
    TempDir tmp("rg_sp_pack");
    const auto checkout = tmp.path() / "Rueckgrat";
    createFakeCheckout(checkout);

    CommandRunner runner;
    SourcePacker packer(runner);

    const auto packed = packer.pack(checkout.string());
    EXPECT_TRUE(packed.ok);
    EXPECT_EQ(packed.httpStatus, 200);
    EXPECT_TRUE(std::filesystem::is_regular_file(packed.archivePath));

    // Extract with --strip-components=1 just like StackManager does.
    const auto extracted = tmp.path() / "extracted";
    std::filesystem::create_directories(extracted);
    const auto tarRes = runner.run(
        {"tar", "-xzf", packed.archivePath.string(), "-C", extracted.string(), "--strip-components=1"});
    std::error_code ec;
    std::filesystem::remove(packed.archivePath, ec);
    EXPECT_EQ(tarRes.exitCode, 0);

    // Verify expected files are present
    EXPECT_TRUE(std::filesystem::is_regular_file(extracted / "rueckgrat" / "hub" / "Dockerfile"));
    EXPECT_TRUE(std::filesystem::is_regular_file(extracted / "rueckgrat" / "node" / "Dockerfile"));
    EXPECT_TRUE(std::filesystem::is_regular_file(extracted / "rueckgrat" / "hub" / "app" / "main.py"));
    EXPECT_TRUE(std::filesystem::is_regular_file(extracted / "changelog.md"));

    // Verify excluded files/dirs are NOT present
    const std::vector<std::filesystem::path> forbidden = {
        extracted / ".git",
        extracted / "build",
        extracted / "build-release",
        extracted / "out",
        extracted / "dist",
        extracted / ".venv",
        extracted / "venv",
        extracted / "rueckgrat" / "hub" / "__pycache__",
        extracted / "rueckgrat" / "hub" / "stale.pyc",
        extracted / "node_modules",
        extracted / ".pytest_cache",
        extracted / ".mypy_cache",
        extracted / ".ruff_cache",
        extracted / ".vscode",
        extracted / "rueckgrat" / ".env",
        extracted / "rueckgrat" / ".env.local",
        extracted / "my_config.json",
        extracted / "rueckgrat" / "config" / "my_hosts.json",
        extracted / "rueckgrat" / "config" / "infrastructure.json",
        extracted / "rueckgrat" / "hub" / "chat.db",
        extracted / "rueckgrat" / "hub" / "chat.db-wal",
        extracted / "rueckgrat" / "hub" / "chat.db-shm",
    };
    for (const auto& p : forbidden) {
        EXPECT_TRUE(!std::filesystem::exists(p));
    }
}

void testHttpSourceTarballEndpoint() {
    TempDir tmp("rg_sp_http");
    const auto checkout = tmp.path() / "Rueckgrat";
    createFakeCheckout(checkout);

    NodeIdentity identity(tmp.path() / "id");
    EXPECT_TRUE(identity.loadOrCreate());

    AgentState state(tmp.path() / "state.json");
    state.setNodeId(identity.getNodeId());
    state.configureAsWorker("cluster-1", "test", "https://127.0.0.1:443", std::string(64, 'a'), "super-secret-agent-token");

    CommandRunner runner;
    HardwareProbe probe(runner, tmp.path());
    LanDiscovery discovery(state, identity, probe, 0);
    PairingManager pairing(state);
    StackManager stackManager(tmp.path() / "agent_data", runner, &state);
    HttpServer server(state, identity, probe, discovery, pairing, stackManager, runner, 0, "127.0.0.1");
    EXPECT_TRUE(server.start());
    const uint16_t port = server.getBoundPort();
    EXPECT_TRUE(port > 0);

    httplib::SSLClient client("127.0.0.1", port);
    client.enable_server_certificate_verification(false);

    // 1. Unauthorized without token
    auto resNoAuth = client.Get("/api/source-tarball?path=" + checkout.string());
    EXPECT_TRUE(static_cast<bool>(resNoAuth));
    EXPECT_EQ(resNoAuth->status, 401);

    // 2. Unauthorized with wrong token
    httplib::Headers badHeaders = {{"Authorization", "Bearer wrong-token"}};
    auto resBadAuth = client.Get("/api/source-tarball?path=" + checkout.string(), badHeaders);
    EXPECT_TRUE(static_cast<bool>(resBadAuth));
    EXPECT_EQ(resBadAuth->status, 401);

    // 3. Bad path returns 400
    httplib::Headers goodHeaders = {{"Authorization", "Bearer super-secret-agent-token"}};
    auto resBadPath = client.Get("/api/source-tarball?path=/", goodHeaders);
    EXPECT_TRUE(static_cast<bool>(resBadPath));
    EXPECT_EQ(resBadPath->status, 400);

    // 4. Valid path returns 200 application/gzip
    auto resOk = client.Get("/api/source-tarball?path=" + checkout.string(), goodHeaders);
    EXPECT_TRUE(static_cast<bool>(resOk));
    EXPECT_EQ(resOk->status, 200);
    EXPECT_EQ(resOk->get_header_value("Content-Type"), "application/gzip");
    EXPECT_TRUE(resOk->body.size() > 20);

    // Verify downloaded tarball extracts cleanly and omits secrets
    const auto dlArchive = tmp.path() / "downloaded.tar.gz";
    {
        std::ofstream out(dlArchive, std::ios::binary | std::ios::trunc);
        out.write(resOk->body.data(), static_cast<std::streamsize>(resOk->body.size()));
    }
    const auto extracted = tmp.path() / "http_extracted";
    std::filesystem::create_directories(extracted);
    const auto tarRes = runner.run(
        {"tar", "-xzf", dlArchive.string(), "-C", extracted.string(), "--strip-components=1"});
    EXPECT_EQ(tarRes.exitCode, 0);
    EXPECT_TRUE(std::filesystem::is_regular_file(extracted / "rueckgrat" / "hub" / "Dockerfile"));
    EXPECT_TRUE(!std::filesystem::exists(extracted / "rueckgrat" / "config" / "infrastructure.json"));

    server.stop();
}

void testPinnedHttpsSourceDownload() {
    TempDir tmp("rg_sp_tls");
    const auto checkout = tmp.path() / "Rueckgrat";
    createFakeCheckout(checkout);

    CommandRunner realRunner;
    SourcePacker packer(realRunner);
    const auto packed = packer.pack(checkout.string());
    EXPECT_TRUE(packed.ok);

    std::ifstream in(packed.archivePath, std::ios::binary);
    const std::string archiveBytes((std::istreambuf_iterator<char>(in)),
                                   std::istreambuf_iterator<char>());
    const std::string archiveSha = SelfUpdater::computeFileSha256(packed.archivePath);
    std::error_code ec;
    std::filesystem::remove(packed.archivePath, ec);
    EXPECT_EQ(archiveSha.size(), static_cast<size_t>(64));

    // Start a self-signed HTTPS server simulating the Hub serving /api/cluster/local-source/<token>
    NodeIdentity hubId(tmp.path() / "hub_id");
    EXPECT_TRUE(hubId.loadOrCreate());

    httplib::SSLServer hubServer(hubId.getCertPath().c_str(), hubId.getKeyPath().c_str());
    EXPECT_TRUE(hubServer.is_valid());
    hubServer.Get("/api/cluster/local-source/tok123", [&](const httplib::Request&, httplib::Response& res) {
        res.status = 200;
        res.set_content(archiveBytes, "application/gzip");
    });

    const int hubPort = hubServer.bind_to_any_port("127.0.0.1");
    EXPECT_TRUE(hubPort > 0);
    std::thread serverThread([&]() { hubServer.listen_after_bind(); });
    std::this_thread::sleep_for(std::chrono::milliseconds(50));

    AgentState state(tmp.path() / "worker_state.json");
    state.configureAsWorker("cluster-1", "test", "https://127.0.0.1:" + std::to_string(hubPort), hubId.getCertFingerprint(), "tok");

    // Mock docker compose while delegating real tar extraction to CommandRunner
    MockCommandRunner runner([&](const std::vector<std::string>& args,
                                 const std::filesystem::path& workingDir) {
        if (!args.empty() && args[0] == "tar") {
            return realRunner.run(args, workingDir);
        }
        return CommandRunner::Result{0, "ok"};
    });

    StackManager stackManager(tmp.path() / "worker_data", runner, &state);

    // 1. Full pinned Hub URL succeeds
    StackManager::StackFiles files;
    files.revision = "rev-1";
    files.composeYml = "services:\n  node:\n    image: alpine\n";
    files.envFile = "FOO=bar\n";
    files.sourceUrl = "https://127.0.0.1:" + std::to_string(hubPort) + "/api/cluster/local-source/tok123";
    files.sourceSha256 = archiveSha;

    const auto applyOk = stackManager.apply(files);
    EXPECT_TRUE(applyOk.ok);

    // 2. Relative /api/cluster/local-source/ URL also resolves against Hub URL and succeeds
    files.revision = "rev-2";
    files.sourceUrl = "/api/cluster/local-source/tok123";
    const auto applyRelOk = stackManager.apply(files);
    EXPECT_TRUE(applyRelOk.ok);

    // 3. Mismatched Hub cert fingerprint is rejected
    state.configureAsWorker("cluster-1", "test", "https://127.0.0.1:" + std::to_string(hubPort), std::string(64, '0'), "tok");
    files.revision = "rev-3";
    files.sourceUrl = "https://127.0.0.1:" + std::to_string(hubPort) + "/api/cluster/local-source/tok123";
    const auto applyBadFp = stackManager.apply(files);
    EXPECT_TRUE(!applyBadFp.ok);
    EXPECT_TRUE(applyBadFp.error.find("fingerprint mismatch") != std::string::npos);

    hubServer.stop();
    if (serverThread.joinable()) {
        serverThread.join();
    }
}

} // namespace

int main() {
    testValidationRejectsInvalidPaths();
    testPackExcludesSecretsAndMatchesStripComponents();
    testHttpSourceTarballEndpoint();
    testPinnedHttpsSourceDownload();
    return g_failures == 0 ? 0 : 1;
}
