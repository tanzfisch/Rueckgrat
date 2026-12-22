#include "log_collector.h"
#include "test_helpers.h"

#include <fstream>

using namespace rueckgrat::agent;
using namespace rueckgrat::agent::test;

int main() {
    // Parameter validation
    {
        LogCollector::Query q;
        std::string err;
        EXPECT_TRUE(LogCollector::parseQuery("", "", "", "", q, err));
        EXPECT_EQ(q.tail, 200);
        EXPECT_TRUE(q.includeAgent);

        EXPECT_TRUE(LogCollector::parseQuery("99999", "15m", "hub", "false", q, err));
        EXPECT_EQ(q.tail, 2000);
        EXPECT_EQ(q.since, std::string("15m"));
        EXPECT_EQ(q.service, std::string("hub"));
        EXPECT_TRUE(!q.includeAgent);

        EXPECT_TRUE(LogCollector::parseQuery("50", "2026-12-22T19:08:09Z", "", "0", q, err));
        EXPECT_TRUE(LogCollector::parseQuery("50", "2026-12-22 19:08:09+13:00", "", "", q, err));
        EXPECT_TRUE(LogCollector::parseQuery("50", "2026-12-22", "", "", q, err));

        EXPECT_TRUE(!LogCollector::parseQuery("abc", "", "", "", q, err));
        EXPECT_TRUE(!LogCollector::parseQuery("0", "", "", "", q, err));
        EXPECT_TRUE(!LogCollector::parseQuery("-5", "", "", "", q, err));
        EXPECT_TRUE(!LogCollector::parseQuery("", "15m; rm -rf /", "", "", q, err));
        EXPECT_TRUE(!LogCollector::parseQuery("", "$(id)", "", "", q, err));
        EXPECT_TRUE(!LogCollector::parseQuery("", "yesterday", "", "", q, err));
        EXPECT_TRUE(!LogCollector::parseQuery("", "", "hub;id", "", q, err));
        EXPECT_TRUE(!LogCollector::parseQuery("", "", "--all", "", q, err));
        EXPECT_TRUE(!LogCollector::parseQuery("", "", "a b", "", q, err));
        EXPECT_TRUE(!LogCollector::parseQuery("", "", "", "maybe", q, err));
    }

    // Level detection
    {
        EXPECT_EQ(LogCollector::detectLevel(R"({"level":"warn","msg":"x"})"), std::string("warn"));
        EXPECT_EQ(LogCollector::detectLevel(R"({"level":"error"})"), std::string("error"));
        EXPECT_EQ(LogCollector::detectLevel("INFO:     127.0.0.1 - GET / 200"), std::string("info"));
        EXPECT_EQ(LogCollector::detectLevel("WARNING:  something"), std::string("warn"));
        EXPECT_EQ(LogCollector::detectLevel("[2026-12-22 10:00:00] ERROR worker died"), std::string("error"));
        EXPECT_EQ(LogCollector::detectLevel("level=debug msg=x"), std::string("debug"));
        EXPECT_EQ(LogCollector::detectLevel("E srv    load_model: failed"), std::string("error"));
        EXPECT_EQ(LogCollector::detectLevel("\x1b[32mINFO\x1b[0m:     ok"), std::string("info"));
        EXPECT_EQ(LogCollector::detectLevel("plain message without a level"), std::string(""));
        EXPECT_EQ(LogCollector::detectLevel("the terrorism word contains none"), std::string(""));
    }

    // Timestamp normalization
    {
        EXPECT_EQ(LogCollector::normalizeTimestamp("2026-12-22T19:08:09.240121418Z"),
                  std::string("2026-12-22T19:08:09.240121Z"));
        EXPECT_EQ(LogCollector::normalizeTimestamp("2026-12-23T08:18:39+13:00"),
                  std::string("2026-12-22T19:18:39Z"));
        EXPECT_EQ(LogCollector::normalizeTimestamp("2026-12-23T01:00:00-0200"),
                  std::string("2026-12-23T03:00:00Z"));
        EXPECT_EQ(LogCollector::normalizeTimestamp("not a timestamp"), std::string(""));
    }

    // Compose log parsing with container -> service mapping
    {
        const std::string output =
            "my_alpha  | 2026-12-22T19:19:19.847412526Z \x1b[32mINFO\x1b[0m:     hello\n"
            "beta-1  | 2026-12-22T19:19:19.645855924Z plain line\n"
            "beta-1  | 2026-12-22T19:19:20.000000000Z Traceback (most recent call last):\n"
            "  File \"x.py\", line 1\n"
            "my_alpha  | 2026-12-22T19:19:21.000000000Z WARNING: careful\n";
        const auto entries = LogCollector::parseComposeLogs(output, {{"my_alpha", "alpha"}, {"beta-1", "beta"}});
        EXPECT_EQ(entries.size(), size_t{4});
        if (entries.size() == 4) {
            EXPECT_EQ(entries[0].service, std::string("alpha"));
            EXPECT_EQ(entries[0].ts, std::string("2026-12-22T19:19:19.847412Z"));
            EXPECT_EQ(entries[0].level, std::string("info"));
            EXPECT_EQ(entries[0].line, std::string("INFO:     hello"));
            EXPECT_EQ(entries[1].service, std::string("beta"));
            EXPECT_EQ(entries[2].line, std::string("Traceback (most recent call last):\n  File \"x.py\", line 1"));
            EXPECT_EQ(entries[3].level, std::string("warn"));
        }
    }

    // Journal parsing
    {
        const std::string output =
            "2026-12-23T08:18:39+13:00 devbox rueckgrat-agent[123]: [rueckgrat-agent] Started v0.51.0 node_id=abc\n"
            "2026-12-23T08:18:40+13:00 devbox rueckgrat-agent[123]: [rueckgrat-agent] Heartbeat failed: timeout\n";
        const auto entries = LogCollector::parseJournal(output);
        EXPECT_EQ(entries.size(), size_t{2});
        if (entries.size() == 2) {
            EXPECT_EQ(entries[0].service, std::string("agent"));
            EXPECT_EQ(entries[0].ts, std::string("2026-12-22T19:18:39Z"));
            EXPECT_EQ(entries[0].line, std::string("Started v0.51.0 node_id=abc"));
            EXPECT_EQ(entries[1].level, std::string("error"));
        }
        EXPECT_EQ(LogCollector::parseJournal("-- No entries --\n").size(), size_t{0});
    }

    // Collection: arguments are passed as a list, results merged chronologically
    {
        TempDir tmp("rg_log_collector");
        std::filesystem::create_directories(tmp.path() / "stack");
        std::ofstream(tmp.path() / "stack" / "compose.yml") << "services: {}\n";
        MockCommandRunner runner([](const std::vector<std::string>& args, const std::filesystem::path&) {
            if (args.size() > 4 && args[4] == "config") {
                return CommandRunner::Result{0, "hub\ncaddy\n"};
            }
            if (args.size() > 4 && args[4] == "ps") {
                return CommandRunner::Result{0, "{\"Name\":\"rueckgrat_hub\",\"Service\":\"hub\"}\n{\"Name\":\"rueckgrat_caddy\",\"Service\":\"caddy\"}\n"};
            }
            if (args.size() > 4 && args[4] == "logs") {
                return CommandRunner::Result{0,
                    "rueckgrat_hub  | 2026-12-22T19:00:05.000000000Z INFO:     hub line\n"
                    "rueckgrat_caddy  | 2026-12-22T19:00:01.000000000Z {\"level\":\"warn\"}\n"};
            }
            if (!args.empty() && args[0] == "journalctl") {
                return CommandRunner::Result{0, "2026-12-23T08:00:03+13:00 devbox rueckgrat-agent[1]: [rueckgrat-agent] Started\n"};
            }
            return CommandRunner::Result{127, ""};
        });
        LogCollector collector(tmp.path() / "stack", runner);
        LogCollector::Query q;
        q.since = "1h";
        q.tail = 50;
        const auto result = collector.collect(q);
        EXPECT_EQ(result.entries.size(), size_t{3});
        if (result.entries.size() == 3) {
            EXPECT_EQ(result.entries[0].service, std::string("caddy"));
            EXPECT_EQ(result.entries[1].service, std::string("agent"));
            EXPECT_EQ(result.entries[2].service, std::string("hub"));
        }
        EXPECT_EQ(result.services.size(), size_t{3});

        bool sawLogs = false;
        bool sawJournal = false;
        for (const auto& call : runner.getInvocations()) {
            if (call.size() > 4 && call[4] == "logs") {
                sawLogs = true;
                const std::vector<std::string> expected = {"docker", "compose", "-f", (tmp.path() / "stack" / "compose.yml").string(),
                                                           "logs", "--timestamps", "--no-color", "--tail", "50", "--since", "1h"};
                EXPECT_TRUE(call == expected);
            }
            if (!call.empty() && call[0] == "journalctl") {
                sawJournal = true;
                EXPECT_EQ(call.back(), std::string("-1hours"));
            }
        }
        EXPECT_TRUE(sawLogs && sawJournal);

        // include_agent=false skips the journal, service=agent skips compose
        q.includeAgent = false;
        EXPECT_EQ(collector.collect(q).entries.size(), size_t{2});
        q.includeAgent = true;
        q.service = "agent";
        const auto agentOnly = collector.collect(q);
        EXPECT_EQ(agentOnly.entries.size(), size_t{1});
    }

    // No stack deployed and no journalctl: empty result, no failure
    {
        TempDir tmp("rg_log_collector_empty");
        MockCommandRunner runner([](const std::vector<std::string>&, const std::filesystem::path&) {
            return CommandRunner::Result{127, ""};
        });
        LogCollector collector(tmp.path() / "stack", runner);
        const auto result = collector.collect(LogCollector::Query{});
        EXPECT_EQ(result.entries.size(), size_t{0});
        EXPECT_EQ(result.services.size(), size_t{1});
        EXPECT_EQ(runner.getInvocations().size(), size_t{1});
    }

    return g_failures == 0 ? 0 : 1;
}
