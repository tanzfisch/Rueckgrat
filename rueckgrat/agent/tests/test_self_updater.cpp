#include "self_updater.h"
#include "test_helpers.h"

#include <fstream>
#include <httplib.h>
#include <sys/stat.h>
#include <thread>

using namespace rueckgrat::agent;
using namespace rueckgrat::agent::test;

int main() {
    TempDir tmp("rg_update");
    const auto targetBin = tmp.path() / "rueckgrat-agent";
    const auto candidateBin = tmp.path() / "candidate-agent";

    {
        std::ofstream out(targetBin, std::ios::binary);
        out << "old-binary-v1";
    }
    {
        std::ofstream out(candidateBin, std::ios::binary);
        out << "new-binary-v2";
    }

    const std::string goodHash = SelfUpdater::computeFileSha256(candidateBin);
    EXPECT_EQ(goodHash.size(), 64u);

    MockCommandRunner runner;
    SelfUpdater updater(targetBin, runner, "rueckgrat-agent");

    // Mismatch rejected, binary untouched
    const auto badRes = updater.applyLocalCandidate(candidateBin, std::string(64, '0'), true);
    EXPECT_TRUE(!badRes.ok);
    EXPECT_TRUE(!badRes.updated);
    EXPECT_EQ(runner.getInvocations().size(), 0u);

    // Matching hash swaps atomically, creates .bak, sets 0755, restarts service
    const auto okRes = updater.applyLocalCandidate(candidateBin, goodHash, true);
    EXPECT_TRUE(okRes.ok);
    EXPECT_TRUE(okRes.updated);

    std::ifstream newIn(targetBin, std::ios::binary);
    std::string newContent((std::istreambuf_iterator<char>(newIn)), std::istreambuf_iterator<char>());
    EXPECT_EQ(newContent, "new-binary-v2");

    std::ifstream bakIn(tmp.path() / "rueckgrat-agent.bak", std::ios::binary);
    std::string bakContent((std::istreambuf_iterator<char>(bakIn)), std::istreambuf_iterator<char>());
    EXPECT_EQ(bakContent, "old-binary-v1");

    struct stat binStat{};
    EXPECT_EQ(::stat(targetBin.c_str(), &binStat), 0);
    EXPECT_EQ((binStat.st_mode & 0777), 0755u);

    const auto calls = runner.getInvocations();
    EXPECT_EQ(calls.size(), 1u);
    if (!calls.empty()) {
        EXPECT_EQ(calls[0].size(), 4u);
        EXPECT_EQ(calls[0][0], "systemctl");
        EXPECT_EQ(calls[0][1], "restart");
        EXPECT_EQ(calls[0][2], "--no-block");
        EXPECT_EQ(calls[0][3], "rueckgrat-agent");
    }

    // HTTP redirect + download + SHA-256 verification + detailed HTTP error reporting
    {
        httplib::Server srv;
        const std::string payload = "downloaded-binary-v3";
        srv.Get("/latest", [](const httplib::Request&, httplib::Response& res) {
            res.set_redirect("/asset/v3", 302);
        });
        srv.Get("/asset/v3", [&payload](const httplib::Request&, httplib::Response& res) {
            res.set_content(payload, "application/octet-stream");
        });
        srv.Get("/missing", [](const httplib::Request&, httplib::Response& res) {
            res.status = 404;
            res.set_content("not found", "text/plain");
        });
        const int port = srv.bind_to_any_port("127.0.0.1");
        EXPECT_TRUE(port > 0);
        std::thread srvThread([&srv]() { srv.listen_after_bind(); });
        while (!srv.is_running()) {
            std::this_thread::sleep_for(std::chrono::milliseconds(5));
        }

        const auto payloadFile = tmp.path() / "expected-v3";
        {
            std::ofstream out(payloadFile, std::ios::binary);
            out << payload;
        }
        const std::string v3Hash = SelfUpdater::computeFileSha256(payloadFile);
        const std::string baseUrl = "http://127.0.0.1:" + std::to_string(port);

        // 404 reports HTTP status in error
        const auto notFoundRes = updater.downloadAndApply(
            {"0.51.4", baseUrl + "/missing", v3Hash}, "0.51.1", false);
        EXPECT_TRUE(!notFoundRes.ok);
        EXPECT_TRUE(!notFoundRes.updated);
        EXPECT_TRUE(notFoundRes.error.find("HTTP 404") != std::string::npos);

        // 302 redirect succeeds and atomically replaces binary
        const auto dlRes = updater.downloadAndApply(
            {"0.51.4", baseUrl + "/latest", v3Hash}, "0.51.1", false);
        EXPECT_TRUE(dlRes.ok);
        EXPECT_TRUE(dlRes.updated);
        std::ifstream v3In(targetBin, std::ios::binary);
        std::string v3Content((std::istreambuf_iterator<char>(v3In)), std::istreambuf_iterator<char>());
        EXPECT_EQ(v3Content, payload);

        srv.stop();
        srvThread.join();
    }


    // Transient 403 / 618 from the release asset storage (GitHub redirect to an unusable signed URL) is retried
    // from the original URL; a permanent 404 is not.
    {
        httplib::Server srv;
        const std::string payload = "downloaded-binary-v4";
        int flakyHits = 0;
        int missingHits = 0;
        srv.Get("/flaky", [](const httplib::Request&, httplib::Response& res) {
            res.set_redirect("/asset/flaky", 302);
        });
        srv.Get("/asset/flaky", [&payload, &flakyHits](const httplib::Request&, httplib::Response& res) {
            ++flakyHits;
            if (flakyHits == 1) {
                res.status = 403;
                res.set_content("<Error><Code>AuthenticationFailed</Code></Error>", "application/xml");
            } else if (flakyHits == 2) {
                res.status = 618;
                res.set_content("jwt:expired", "text/plain");
            } else {
                res.set_content(payload, "application/octet-stream");
            }
        });
        srv.Get("/gone", [&missingHits](const httplib::Request&, httplib::Response& res) {
            ++missingHits;
            res.status = 404;
        });
        const int port = srv.bind_to_any_port("127.0.0.1");
        EXPECT_TRUE(port > 0);
        std::thread srvThread([&srv]() { srv.listen_after_bind(); });
        while (!srv.is_running()) {
            std::this_thread::sleep_for(std::chrono::milliseconds(5));
        }

        const auto payloadFile = tmp.path() / "expected-v4";
        {
            std::ofstream out(payloadFile, std::ios::binary);
            out << payload;
        }
        const std::string v4Hash = SelfUpdater::computeFileSha256(payloadFile);
        const std::string baseUrl = "http://127.0.0.1:" + std::to_string(port);

        const auto goneRes = updater.downloadAndApply(
            {"0.52.0", baseUrl + "/gone", v4Hash}, "0.51.10", false);
        EXPECT_TRUE(!goneRes.ok);
        EXPECT_EQ(missingHits, 1);

        const auto flakyRes = updater.downloadAndApply(
            {"0.52.0", baseUrl + "/flaky", v4Hash}, "0.51.10", false);
        EXPECT_TRUE(flakyRes.ok);
        EXPECT_TRUE(flakyRes.updated);
        EXPECT_EQ(flakyHits, 3);
        std::ifstream v4In(targetBin, std::ios::binary);
        std::string v4Content((std::istreambuf_iterator<char>(v4In)), std::istreambuf_iterator<char>());
        EXPECT_EQ(v4Content, payload);

        srv.stop();
        srvThread.join();
    }

    return g_failures == 0 ? 0 : 1;
}
