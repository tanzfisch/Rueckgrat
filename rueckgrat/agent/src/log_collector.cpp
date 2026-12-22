#include "log_collector.h"

#include <nlohmann/json.hpp>

#include <algorithm>
#include <cctype>
#include <ctime>
#include <regex>
#include <sstream>
#include <unordered_map>

namespace rueckgrat::agent {

namespace {

std::string trim(const std::string& text) {
    size_t begin = 0;
    size_t end = text.size();
    while (begin < end && std::isspace(static_cast<unsigned char>(text[begin]))) {
        ++begin;
    }
    while (end > begin && std::isspace(static_cast<unsigned char>(text[end - 1]))) {
        --end;
    }
    return text.substr(begin, end - begin);
}

std::string toLower(std::string text) {
    std::transform(text.begin(), text.end(), text.begin(),
                   [](unsigned char c) { return static_cast<char>(std::tolower(c)); });
    return text;
}

std::string normalizeLevel(const std::string& raw) {
    const std::string level = toLower(raw);
    if (level == "error" || level == "err" || level == "fatal" || level == "critical" || level == "crit"
        || level == "panic" || level == "severe") {
        return "error";
    }
    if (level == "warn" || level == "warning") {
        return "warn";
    }
    if (level == "info" || level == "notice") {
        return "info";
    }
    if (level == "debug" || level == "trace") {
        return "debug";
    }
    return {};
}

bool isTimestampToken(const std::string& token) {
    // 2026-12-22T19:08:09...
    if (token.size() < 19) {
        return false;
    }
    for (size_t i = 0; i < 19; ++i) {
        const char c = token[i];
        if (i == 4 || i == 7) {
            if (c != '-') return false;
        } else if (i == 10) {
            if (c != 'T') return false;
        } else if (i == 13 || i == 16) {
            if (c != ':') return false;
        } else if (!std::isdigit(static_cast<unsigned char>(c))) {
            return false;
        }
    }
    return true;
}

std::int64_t daysFromCivil(int y, unsigned m, unsigned d) {
    y -= m <= 2;
    const std::int64_t era = (y >= 0 ? y : y - 399) / 400;
    const unsigned yoe = static_cast<unsigned>(y - era * 400);
    const unsigned doy = (153 * (m + (m > 2 ? -3 : 9)) + 2) / 5 + d - 1;
    const unsigned doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
    return era * 146097 + static_cast<std::int64_t>(doe) - 719468;
}

} // namespace

LogCollector::LogCollector(std::filesystem::path stackDir, const CommandRunner& runner)
    : m_stackDir(std::move(stackDir)),
      m_runner(runner) {}

bool LogCollector::isValidSince(const std::string& since) {
    if (since.empty()) {
        return true;
    }
    static const std::regex relative(R"(^[0-9]{1,5}[smhd]$)");
    static const std::regex iso(
        R"(^[0-9]{4}-[0-9]{2}-[0-9]{2}([T ][0-9]{2}:[0-9]{2}(:[0-9]{2}(\.[0-9]{1,9})?)?(Z|[+-][0-9]{2}:?[0-9]{2})?)?$)");
    return std::regex_match(since, relative) || std::regex_match(since, iso);
}

bool LogCollector::isValidService(const std::string& service) {
    if (service.empty()) {
        return true;
    }
    if (service.size() > 64 || !std::isalnum(static_cast<unsigned char>(service.front()))) {
        return false;
    }
    return std::all_of(service.begin(), service.end(), [](unsigned char c) {
        return std::isalnum(c) || c == '_' || c == '-' || c == '.';
    });
}

bool LogCollector::parseQuery(const std::string& tail,
                              const std::string& since,
                              const std::string& service,
                              const std::string& includeAgent,
                              Query& query,
                              std::string& error) {
    query = Query{};
    if (!tail.empty()) {
        if (tail.size() > 9 || !std::all_of(tail.begin(), tail.end(), [](unsigned char c) { return std::isdigit(c); })) {
            error = "tail must be a positive integer";
            return false;
        }
        const long value = std::stol(tail);
        if (value < 1) {
            error = "tail must be a positive integer";
            return false;
        }
        query.tail = static_cast<int>(std::min<long>(value, kMaxTail));
    }
    if (!isValidSince(since)) {
        error = "since must be a relative duration like 15m, 1h, 24h or an ISO-8601 date/time";
        return false;
    }
    query.since = since;
    if (!isValidService(service)) {
        error = "service must contain only letters, digits, '_', '-' or '.'";
        return false;
    }
    query.service = service;
    if (!includeAgent.empty()) {
        const std::string value = toLower(includeAgent);
        if (value == "true" || value == "1" || value == "yes") {
            query.includeAgent = true;
        } else if (value == "false" || value == "0" || value == "no") {
            query.includeAgent = false;
        } else {
            error = "include_agent must be true or false";
            return false;
        }
    }
    return true;
}

std::string LogCollector::stripAnsi(const std::string& text) {
    std::string out;
    out.reserve(text.size());
    for (size_t i = 0; i < text.size(); ++i) {
        if (text[i] == '\x1b' && i + 1 < text.size() && text[i + 1] == '[') {
            i += 2;
            while (i < text.size() && !(text[i] >= '@' && text[i] <= '~')) {
                ++i;
            }
            continue;
        }
        if (text[i] != '\r') {
            out.push_back(text[i]);
        }
    }
    return out;
}

std::string LogCollector::detectLevel(const std::string& line) {
    const std::string text = stripAnsi(line);

    // JSON logs (caddy, structlog): "level":"warn"
    static const std::regex jsonLevel(R"REGEX("(?:level|levelname|severity)"\s*:\s*"([A-Za-z]+)")REGEX");
    std::smatch match;
    if (std::regex_search(text, match, jsonLevel)) {
        const std::string level = normalizeLevel(match[1].str());
        if (!level.empty()) {
            return level;
        }
    }

    // Python logging / uvicorn: "INFO:     ...", "WARNING:..."
    static const std::regex pythonLevel(R"(^\s*(DEBUG|INFO|NOTICE|WARNING|WARN|ERROR|CRITICAL|FATAL)\s*:)");
    if (std::regex_search(text, match, pythonLevel)) {
        return normalizeLevel(match[1].str());
    }

    // Bracketed or key/value levels: "[warn]", "level=error", "lvl=info"
    static const std::regex bracketLevel(
        R"((?:\[|\b(?:level|lvl)=)(DEBUG|TRACE|INFO|NOTICE|WARN|WARNING|ERROR|ERR|CRITICAL|FATAL|PANIC)\b)",
        std::regex::icase);
    if (std::regex_search(text, match, bracketLevel)) {
        return normalizeLevel(match[1].str());
    }

    // llama.cpp style single-letter prefixes at line start: "E srv ...", "W ..."
    static const std::regex llamaLevel(R"(^([EWID]) [a-z_]+ )");
    if (std::regex_search(text, match, llamaLevel)) {
        const std::string letter = match[1].str();
        if (letter == "E") return "error";
        if (letter == "W") return "warn";
        if (letter == "I") return "info";
        return "debug";
    }

    // Standalone upper-case level words anywhere, e.g. "2026-.. ERROR something failed"
    static const std::regex wordLevel(R"(\b(TRACE|DEBUG|INFO|NOTICE|WARNING|WARN|ERROR|CRITICAL|FATAL)\b)");
    if (std::regex_search(text, match, wordLevel)) {
        return normalizeLevel(match[1].str());
    }

    // Lower-case words only count with a separator: "error:", "warn -"
    static const std::regex lowerLevel(R"(\b(trace|debug|info|notice|warning|warn|error|fatal)\b\s*[:=\-])");
    if (std::regex_search(text, match, lowerLevel)) {
        return normalizeLevel(match[1].str());
    }
    return {};
}

std::string LogCollector::normalizeTimestamp(const std::string& timestamp) {
    if (!isTimestampToken(timestamp)) {
        return {};
    }
    size_t pos = 19;
    std::string fraction;
    if (pos < timestamp.size() && timestamp[pos] == '.') {
        size_t end = pos + 1;
        while (end < timestamp.size() && std::isdigit(static_cast<unsigned char>(timestamp[end]))) {
            ++end;
        }
        fraction = timestamp.substr(pos, std::min<size_t>(end - pos, 7));
        pos = end;
    }
    int offsetSeconds = 0;
    if (pos < timestamp.size() && (timestamp[pos] == '+' || timestamp[pos] == '-')) {
        std::string offset = timestamp.substr(pos + 1);
        offset.erase(std::remove(offset.begin(), offset.end(), ':'), offset.end());
        if (offset.size() != 4) {
            return {};
        }
        const int sign = timestamp[pos] == '-' ? -1 : 1;
        offsetSeconds = sign * (std::stoi(offset.substr(0, 2)) * 3600 + std::stoi(offset.substr(2, 2)) * 60);
    }

    const int year = std::stoi(timestamp.substr(0, 4));
    const int month = std::stoi(timestamp.substr(5, 2));
    const int day = std::stoi(timestamp.substr(8, 2));
    const int hour = std::stoi(timestamp.substr(11, 2));
    const int minute = std::stoi(timestamp.substr(14, 2));
    const int second = std::stoi(timestamp.substr(17, 2));
    const std::int64_t epoch = daysFromCivil(year, static_cast<unsigned>(month), static_cast<unsigned>(day)) * 86400
        + hour * 3600 + minute * 60 + second - offsetSeconds;
    const std::time_t t = static_cast<std::time_t>(epoch);
    std::tm utc{};
    gmtime_r(&t, &utc);
    char buf[32];
    std::strftime(buf, sizeof(buf), "%Y-%m-%dT%H:%M:%S", &utc);
    return std::string(buf) + fraction + "Z";
}

std::vector<LogCollector::Entry> LogCollector::parseComposeLogs(
    const std::string& output,
    const std::unordered_map<std::string, std::string>& containerNames) {
    std::vector<Entry> entries;
    std::istringstream stream(output);
    std::string raw;
    while (std::getline(stream, raw)) {
        const std::string line = stripAnsi(raw);
        if (trim(line).empty()) {
            continue;
        }
        Entry entry;
        std::string rest = line;
        const size_t separator = line.find(" | ");
        if (separator != std::string::npos) {
            const std::string prefix = trim(line.substr(0, separator));
            if (!prefix.empty() && prefix.find(' ') == std::string::npos) {
                entry.service = prefix;
                rest = line.substr(separator + 3);
            }
        }
        const size_t space = rest.find(' ');
        const std::string first = rest.substr(0, space);
        if (isTimestampToken(first)) {
            entry.ts = normalizeTimestamp(first);
            rest = (space == std::string::npos) ? std::string{} : rest.substr(space + 1);
        }
        if (const auto it = containerNames.find(entry.service); it != containerNames.end()) {
            entry.service = it->second;
        }
        if (entry.service.empty() && entry.ts.empty()) {
            // continuation of a multi-line message or a compose notice
            if (!entries.empty()) {
                entries.back().line += "\n" + rest;
            }
            continue;
        }
        entry.line = rest;
        entry.level = detectLevel(rest);
        entries.push_back(std::move(entry));
    }
    return entries;
}

std::vector<LogCollector::Entry> LogCollector::parseJournal(const std::string& output) {
    std::vector<Entry> entries;
    std::istringstream stream(output);
    std::string raw;
    static const std::string agentPrefix = "[rueckgrat-agent] ";
    while (std::getline(stream, raw)) {
        const std::string line = stripAnsi(raw);
        if (trim(line).empty() || trim(line) == "-- No entries --") {
            continue;
        }
        const size_t space = line.find(' ');
        const std::string first = line.substr(0, space);
        if (!isTimestampToken(first) || space == std::string::npos) {
            if (!entries.empty()) {
                entries.back().line += "\n" + line;
            }
            continue;
        }
        Entry entry;
        entry.ts = normalizeTimestamp(first);
        entry.service = "agent";
        std::string rest = line.substr(space + 1);
        // "<host> <identifier>[pid]: message"
        const size_t hostEnd = rest.find(' ');
        if (hostEnd != std::string::npos) {
            rest = rest.substr(hostEnd + 1);
        }
        const size_t colon = rest.find(": ");
        if (colon != std::string::npos) {
            rest = rest.substr(colon + 2);
        }
        if (rest.rfind(agentPrefix, 0) == 0) {
            rest = rest.substr(agentPrefix.size());
        }
        entry.line = rest;
        entry.level = detectLevel(rest);
        if (entry.level.empty() && toLower(rest).find("failed") != std::string::npos) {
            entry.level = "error";
        }
        entries.push_back(std::move(entry));
    }
    return entries;
}

std::string LogCollector::journalSince(const std::string& since) {
    static const std::regex relative(R"(^([0-9]{1,5})([smhd])$)");
    std::smatch match;
    if (std::regex_match(since, match, relative)) {
        static const std::unordered_map<std::string, std::string> units = {
            {"s", "seconds"}, {"m", "minutes"}, {"h", "hours"}, {"d", "days"}};
        return "-" + match[1].str() + units.at(match[2].str());
    }
    std::string value = since;
    std::replace(value.begin(), value.end(), 'T', ' ');
    return value;
}

std::optional<std::int64_t> LogCollector::parseUtc(const std::string& ts) {
    if (!isTimestampToken(ts)) {
        return std::nullopt;
    }
    const std::int64_t seconds = daysFromCivil(std::stoi(ts.substr(0, 4)),
                                               static_cast<unsigned>(std::stoi(ts.substr(5, 2))),
                                               static_cast<unsigned>(std::stoi(ts.substr(8, 2)))) * 86400
        + std::stoi(ts.substr(11, 2)) * 3600 + std::stoi(ts.substr(14, 2)) * 60 + std::stoi(ts.substr(17, 2));
    std::int64_t micros = 0;
    if (ts.size() > 20 && ts[19] == '.') {
        std::string fraction;
        for (size_t i = 20; i < ts.size() && std::isdigit(static_cast<unsigned char>(ts[i])) && fraction.size() < 6; ++i) {
            fraction.push_back(ts[i]);
        }
        while (fraction.size() < 6) {
            fraction.push_back('0');
        }
        micros = std::stoll(fraction);
    }
    return seconds * 1000000 + micros;
}

std::unordered_map<std::string, std::string> LogCollector::listContainerNames() const {
    std::unordered_map<std::string, std::string> names;
    const auto composePath = m_stackDir / "compose.yml";
    const auto res = m_runner.run(
        {"docker", "compose", "-f", composePath.string(), "ps", "-a", "--format", "json"}, m_stackDir);
    if (res.exitCode != 0) {
        return names;
    }
    auto addEntry = [&](const nlohmann::json& obj) {
        if (!obj.is_object()) {
            return;
        }
        const std::string name = obj.value("Name", std::string{});
        const std::string service = obj.value("Service", std::string{});
        if (!name.empty() && !service.empty()) {
            names[name] = service;
        }
    };
    try {
        const auto parsed = nlohmann::json::parse(res.output);
        if (parsed.is_array()) {
            for (const auto& item : parsed) {
                addEntry(item);
            }
            return names;
        }
        addEntry(parsed);
        return names;
    } catch (const std::exception&) {
        // Docker Compose v2 emits NDJSON (one object per line)
    }
    std::istringstream lines(res.output);
    std::string line;
    while (std::getline(lines, line)) {
        try {
            addEntry(nlohmann::json::parse(line));
        } catch (const std::exception&) {
            continue;
        }
    }
    return names;
}

std::vector<std::string> LogCollector::listComposeServices() const {
    std::vector<std::string> services;
    const auto composePath = m_stackDir / "compose.yml";
    const auto res = m_runner.run(
        {"docker", "compose", "-f", composePath.string(), "config", "--services"}, m_stackDir);
    if (res.exitCode != 0) {
        return services;
    }
    std::istringstream stream(res.output);
    std::string line;
    while (std::getline(stream, line)) {
        const std::string service = trim(line);
        if (!service.empty() && isValidService(service)) {
            services.push_back(service);
        }
    }
    std::sort(services.begin(), services.end());
    return services;
}

LogCollector::Result LogCollector::collect(const Query& query) const {
    Result result;
    std::error_code ec;
    const auto composePath = m_stackDir / "compose.yml";
    const bool haveStack = std::filesystem::exists(composePath, ec);
    const bool agentOnly = query.service == "agent";

    if (haveStack) {
        result.services = listComposeServices();
    }
    result.services.push_back("agent");

    if (haveStack && !agentOnly) {
        std::vector<std::string> args = {"docker", "compose", "-f", composePath.string(), "logs",
                                         "--timestamps", "--no-color", "--tail", std::to_string(query.tail)};
        if (!query.since.empty()) {
            args.push_back("--since");
            args.push_back(query.since);
        }
        if (!query.service.empty()) {
            args.push_back(query.service);
        }
        const auto res = m_runner.run(args, m_stackDir);
        if (res.exitCode == 0) {
            result.entries = parseComposeLogs(res.output, listContainerNames());
        } else {
            result.warnings.push_back("docker compose logs failed");
        }
    }

    if (query.includeAgent && (query.service.empty() || agentOnly)) {
        std::vector<std::string> args = {"journalctl", "-u", "rueckgrat-agent", "-n", std::to_string(query.tail),
                                         "--output=short-iso", "--no-pager", "-q"};
        if (!query.since.empty()) {
            args.push_back("--since");
            args.push_back(journalSince(query.since));
        }
        const auto res = m_runner.run(args, {});
        if (res.exitCode == 0) {
            for (auto& entry : parseJournal(res.output)) {
                result.entries.push_back(std::move(entry));
            }
        }
    }

    std::stable_sort(result.entries.begin(), result.entries.end(), [](const Entry& a, const Entry& b) {
        const auto ta = parseUtc(a.ts);
        const auto tb = parseUtc(b.ts);
        if (!ta.has_value() || !tb.has_value()) {
            return false;
        }
        return *ta < *tb;
    });
    return result;
}

} // namespace rueckgrat::agent
