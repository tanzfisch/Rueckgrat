#include "self_updater.h"
#include "test_helpers.h"

#include <fstream>
#include <sys/stat.h>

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
        EXPECT_EQ(calls[0][0], "systemctl");
        EXPECT_EQ(calls[0][1], "restart");
        EXPECT_EQ(calls[0][2], "rueckgrat-agent");
    }

    return g_failures == 0 ? 0 : 1;
}
