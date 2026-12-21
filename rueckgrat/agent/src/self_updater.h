#pragma once

#include <filesystem>
#include <string>

#include "command_runner.h"

namespace rueckgrat::agent {

class SelfUpdater {
public:
    struct UpdateDirective {
        std::string version;
        std::string downloadUrl;
        std::string sha256;
    };

    struct Result {
        bool ok = false;
        bool updated = false;
        std::string error;
    };

    SelfUpdater(std::filesystem::path targetBinaryPath,
                const CommandRunner& runner,
                std::string serviceName = "rueckgrat-agent");

    static std::string computeFileSha256(const std::filesystem::path& filePath);

    Result applyLocalCandidate(const std::filesystem::path& candidatePath,
                               const std::string& expectedSha256,
                               bool triggerRestart = true) const;

    Result downloadAndApply(const UpdateDirective& directive,
                            const std::string& currentVersion,
                            bool triggerRestart = true) const;

private:
    static std::string toLowerHex(std::string value);

    std::filesystem::path m_targetBinaryPath;
    const CommandRunner& m_runner;
    std::string m_serviceName;
};

} // namespace rueckgrat::agent
