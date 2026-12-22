#pragma once

#include <filesystem>
#include <string>
#include <vector>

#include "command_runner.h"

namespace rueckgrat::agent {

class SourcePacker {
public:
    struct PackResult {
        bool ok = false;
        int httpStatus = 200;
        std::filesystem::path archivePath;
        std::string error;
    };

    explicit SourcePacker(const CommandRunner& runner);

    static bool validateCheckoutPath(const std::string& rawPath,
                                     std::filesystem::path& outCanonical,
                                     std::string& outError,
                                     int& outStatus);

    static const std::vector<std::string>& excludePatterns();

    PackResult pack(const std::string& rawPath) const;

private:
    const CommandRunner& m_runner;
};

} // namespace rueckgrat::agent
