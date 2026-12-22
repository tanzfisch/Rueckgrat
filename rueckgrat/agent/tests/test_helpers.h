#pragma once

#include <cstdlib>
#include <filesystem>
#include <functional>
#include <iostream>
#include <mutex>
#include <string>
#include <unistd.h>
#include <vector>

#include "command_runner.h"

namespace rueckgrat::agent::test {

class TempDir {
public:
    explicit TempDir(const std::string& prefix) {
        std::string tmpl = (std::filesystem::temp_directory_path() / (prefix + "_XXXXXX")).string();
        std::vector<char> buf(tmpl.begin(), tmpl.end());
        buf.push_back('\0');
        char* created = ::mkdtemp(buf.data());
        if (created != nullptr) {
            m_path = created;
        }
    }

    ~TempDir() {
        if (!m_path.empty()) {
            std::error_code ec;
            std::filesystem::remove_all(m_path, ec);
        }
    }

    const std::filesystem::path& path() const {
        return m_path;
    }

private:
    std::filesystem::path m_path;
};

class MockCommandRunner : public CommandRunner {
public:
    using Handler = std::function<Result(const std::vector<std::string>&, const std::filesystem::path&)>;

    explicit MockCommandRunner(Handler handler = {})
        : m_handler(std::move(handler)) {}

    Result run(const std::vector<std::string>& args,
               const std::filesystem::path& workingDir = {}) const override {
        {
            std::lock_guard<std::mutex> lock(m_mutex);
            m_invocations.push_back(args);
        }
        if (m_handler) {
            return m_handler(args, workingDir);
        }
        return {0, {}};
    }

    Result runStreaming(const std::vector<std::string>& args,
                        const std::filesystem::path& workingDir,
                        const OutputCallback& onOutput,
                        CancelHandle* cancelHandle = nullptr) const override {
        if (cancelHandle != nullptr && cancelHandle->isCanceled()) {
            return {-1, {}, true};
        }
        Result result = run(args, workingDir);
        if (onOutput && !result.output.empty()) {
            onOutput(result.output);
        }
        if (cancelHandle != nullptr && cancelHandle->isCanceled()) {
            result.canceled = true;
        }
        return result;
    }

    std::vector<std::vector<std::string>> getInvocations() const {
        std::lock_guard<std::mutex> lock(m_mutex);
        return m_invocations;
    }

private:
    Handler m_handler;
    mutable std::mutex m_mutex;
    mutable std::vector<std::vector<std::string>> m_invocations;
};

inline int g_failures = 0;

} // namespace rueckgrat::agent::test

#define EXPECT_TRUE(cond)                                                                     \
    do {                                                                                      \
        if (!(cond)) {                                                                        \
            std::cerr << __FILE__ << ":" << __LINE__ << " EXPECT_TRUE failed: " #cond "\n";  \
            ++rueckgrat::agent::test::g_failures;                                             \
        }                                                                                     \
    } while (false)

#define EXPECT_EQ(a, b)                                                                       \
    do {                                                                                      \
        const auto& lhs__ = (a);                                                              \
        const auto& rhs__ = (b);                                                              \
        if (!(lhs__ == rhs__)) {                                                              \
            std::cerr << __FILE__ << ":" << __LINE__ << " EXPECT_EQ failed: " #a " != " #b    \
                      << " (" << lhs__ << " vs " << rhs__ << ")\n";                          \
            ++rueckgrat::agent::test::g_failures;                                             \
        }                                                                                     \
    } while (false)
