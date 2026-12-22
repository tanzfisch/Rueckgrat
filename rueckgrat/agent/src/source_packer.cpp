#include "source_packer.h"

#include <unistd.h>

#include <system_error>
#include <vector>

namespace rueckgrat::agent {

SourcePacker::SourcePacker(const CommandRunner& runner)
    : m_runner(runner) {}

const std::vector<std::string>& SourcePacker::excludePatterns() {
    static const std::vector<std::string> kPatterns = {
        ".git",
        "build",
        "build-*",
        "out",
        "dist",
        ".venv",
        "venv",
        "__pycache__",
        "*.pyc",
        "node_modules",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        ".vscode",
        ".env",
        ".env.*",
        "my_config.json",
        "my_*.json",
        "infrastructure.json",
        "*.db",
        "*.db-wal",
        "*.db-shm",
    };
    return kPatterns;
}

bool SourcePacker::validateCheckoutPath(const std::string& rawPath,
                                        std::filesystem::path& outCanonical,
                                        std::string& outError,
                                        int& outStatus) {
    if (rawPath.empty()) {
        outStatus = 400;
        outError = "Missing path parameter";
        return false;
    }

    const std::filesystem::path inputPath(rawPath);
    if (!inputPath.is_absolute()) {
        outStatus = 400;
        outError = "Local source path must be an absolute path";
        return false;
    }

    std::error_code ec;
    if (!std::filesystem::exists(inputPath, ec) || ec) {
        outStatus = 404;
        outError = "Local source path does not exist: " + rawPath;
        return false;
    }
    if (!std::filesystem::is_directory(inputPath, ec) || ec) {
        outStatus = 400;
        outError = "Local source path is not a directory: " + rawPath;
        return false;
    }

    const std::filesystem::path canonical = std::filesystem::canonical(inputPath, ec);
    if (ec || canonical.empty()) {
        outStatus = 400;
        outError = "Could not resolve local source path: " + rawPath;
        return false;
    }
    if (canonical == canonical.root_path()) {
        outStatus = 400;
        outError = "Refusing to pack filesystem root directory";
        return false;
    }

    const bool hasHubDockerfile =
        std::filesystem::is_regular_file(canonical / "rueckgrat" / "hub" / "Dockerfile", ec);
    ec.clear();
    const bool hasNodeDockerfile =
        std::filesystem::is_regular_file(canonical / "rueckgrat" / "node" / "Dockerfile", ec);
    if (!hasHubDockerfile && !hasNodeDockerfile) {
        outStatus = 400;
        outError = "Directory does not look like a Rueckgrat checkout "
                   "(missing rueckgrat/hub/Dockerfile and rueckgrat/node/Dockerfile): "
                   + canonical.string();
        return false;
    }

    outCanonical = canonical;
    outStatus = 200;
    outError.clear();
    return true;
}

SourcePacker::PackResult SourcePacker::pack(const std::string& rawPath) const {
    PackResult result;
    std::filesystem::path canonical;
    if (!validateCheckoutPath(rawPath, canonical, result.error, result.httpStatus)) {
        return result;
    }

    std::error_code ec;
    const auto tempDir = std::filesystem::temp_directory_path(ec);
    if (ec || tempDir.empty()) {
        result.httpStatus = 500;
        result.error = "Failed to resolve temporary directory";
        return result;
    }

    std::string tmpl = (tempDir / "rg_source_XXXXXX").string();
    std::vector<char> buf(tmpl.begin(), tmpl.end());
    buf.push_back('\0');
    const int fd = ::mkstemp(buf.data());
    if (fd < 0) {
        result.httpStatus = 500;
        result.error = "Failed to create temporary archive file";
        return result;
    }
    ::close(fd);

    const std::filesystem::path archivePath(buf.data());

    std::vector<std::string> args = {
        "tar",
        "-czf",
        archivePath.string(),
    };
    for (const auto& pattern : excludePatterns()) {
        args.push_back("--exclude=" + pattern);
    }
    // Prefix all archive members with a single top-level directory so
    // StackManager's tar --strip-components=1 matches GitHub archive layout.
    // flags=S prevents rewriting relative symlink targets.
    args.push_back("--transform=flags=S;s,^\\.,rueckgrat-local,");
    args.push_back("-C");
    args.push_back(canonical.string());
    args.push_back(".");

    const auto cmdRes = m_runner.run(args);
    if (cmdRes.exitCode != 0) {
        std::filesystem::remove(archivePath, ec);
        result.httpStatus = 500;
        result.error = "Failed to pack local source archive (tar exit "
            + std::to_string(cmdRes.exitCode) + ")";
        if (!cmdRes.output.empty()) {
            const size_t maxLen = 500;
            const std::string tail = cmdRes.output.size() > maxLen
                ? cmdRes.output.substr(cmdRes.output.size() - maxLen)
                : cmdRes.output;
            result.error += ": " + tail;
        }
        return result;
    }

    result.ok = true;
    result.httpStatus = 200;
    result.archivePath = archivePath;
    return result;
}

} // namespace rueckgrat::agent
