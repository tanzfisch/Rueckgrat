#pragma once

#include <cstdint>
#include <filesystem>
#include <optional>
#include <string>
#include <unordered_map>
#include <vector>


#include "command_runner.h"

namespace rueckgrat::agent {

// Collects recent timestamped log lines of a node's Docker Compose stack and of the
// rueckgrat-agent systemd service for GET /api/logs.
class LogCollector {
public:
    static constexpr int kDefaultTail = 200;
    static constexpr int kMaxTail = 2000;

    struct Query {
        int tail = kDefaultTail;
        std::string since;    // empty, relative duration (15m, 1h, 24h) or ISO-8601 date/time
        std::string service;  // empty for all services, "agent" for the agent journal only
        bool includeAgent = true;
    };

    struct Entry {
        std::string ts;       // ISO-8601 UTC, empty when the line had no timestamp
        std::string service;
        std::string level;    // error, warn, info, debug or empty
        std::string line;
    };

    struct Result {
        std::vector<Entry> entries;
        std::vector<std::string> services;
        std::vector<std::string> warnings;
    };

    LogCollector(std::filesystem::path stackDir, const CommandRunner& runner);

    // Validates raw query parameters. Returns false and sets error on invalid input.
    static bool parseQuery(const std::string& tail,
                           const std::string& since,
                           const std::string& service,
                           const std::string& includeAgent,
                           Query& query,
                           std::string& error);

    static bool isValidSince(const std::string& since);
    static bool isValidService(const std::string& service);
    static std::string detectLevel(const std::string& line);
    static std::string stripAnsi(const std::string& text);
    // Normalizes docker (RFC 3339, UTC) and journalctl short-iso timestamps to UTC ISO-8601.
    static std::string normalizeTimestamp(const std::string& timestamp);
    // containerNames maps compose container names to service names (prefixes are container names).
    static std::vector<Entry> parseComposeLogs(
        const std::string& output,
        const std::unordered_map<std::string, std::string>& containerNames = {});
    static std::vector<Entry> parseJournal(const std::string& output);

    Result collect(const Query& query) const;

private:
    static std::string journalSince(const std::string& since);
    static std::optional<std::int64_t> parseUtc(const std::string& normalizedTs);
    std::vector<std::string> listComposeServices() const;
    std::unordered_map<std::string, std::string> listContainerNames() const;

    std::filesystem::path m_stackDir;
    const CommandRunner& m_runner;
};

} // namespace rueckgrat::agent
