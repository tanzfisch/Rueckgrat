#include "node_identity.h"
#include "test_helpers.h"

#include <sys/stat.h>

using namespace rueckgrat::agent;
using namespace rueckgrat::agent::test;

int main() {
    TempDir tmp("rg_identity");

    NodeIdentity first(tmp.path());
    EXPECT_TRUE(first.loadOrCreate());
    EXPECT_EQ(first.getCertFingerprint().size(), 64u);
    EXPECT_EQ(first.getNodeId().size(), 32u);
    EXPECT_TRUE(std::filesystem::exists(first.getCertPath()));
    EXPECT_TRUE(std::filesystem::exists(first.getKeyPath()));

    struct stat keyStat{};
    EXPECT_EQ(::stat(first.getKeyPath().c_str(), &keyStat), 0);
    EXPECT_EQ((keyStat.st_mode & 0777), 0600u);

    NodeIdentity second(tmp.path());
    EXPECT_TRUE(second.loadOrCreate());
    EXPECT_EQ(second.getCertFingerprint(), first.getCertFingerprint());
    EXPECT_EQ(second.getNodeId(), first.getNodeId());

    return g_failures == 0 ? 0 : 1;
}
