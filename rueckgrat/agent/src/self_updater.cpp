#include "self_updater.h"

#include <algorithm>
#include <array>
#include <cctype>
#include <fstream>
#include <iomanip>
#include <memory>
#include <sstream>
#include <sys/stat.h>

#include <httplib.h>
#include <openssl/evp.h>

namespace rueckgrat::agent {

SelfUpdater::SelfUpdater(std::filesystem::path targetBinaryPath,
                         const CommandRunner& runner,
                         std::string serviceName)
    : m_targetBinaryPath(std::move(targetBinaryPath)),
      m_runner(runner),
      m_serviceName(std::move(serviceName)) {}

std::string SelfUpdater::computeFileSha256(const std::filesystem::path& filePath) {
    std::ifstream input(filePath, std::ios::binary);
    if (!input.is_open()) {
        return {};
    }

    using MdCtxPtr = std::unique_ptr<EVP_MD_CTX, decltype(&EVP_MD_CTX_free)>;
    MdCtxPtr ctx(EVP_MD_CTX_new(), &EVP_MD_CTX_free);
    if (!ctx || EVP_DigestInit_ex(ctx.get(), EVP_sha256(), nullptr) != 1) {
        return {};
    }

    std::array<char, 8192> buffer{};
    while (input.good()) {
        input.read(buffer.data(), static_cast<std::streamsize>(buffer.size()));
        const auto count = input.gcount();
        if (count > 0) {
            if (EVP_DigestUpdate(ctx.get(), buffer.data(), static_cast<size_t>(count)) != 1) {
                return {};
            }
        }
    }

    std::array<unsigned char, EVP_MAX_MD_SIZE> digest{};
    unsigned int digestLen = 0;
    if (EVP_DigestFinal_ex(ctx.get(), digest.data(), &digestLen) != 1) {
        return {};
    }

    std::ostringstream oss;
    oss << std::hex << std::setfill('0');
    for (unsigned int i = 0; i < digestLen; ++i) {
        oss << std::setw(2) << static_cast<unsigned int>(digest[i]);
    }
    return oss.str();
}

SelfUpdater::Result SelfUpdater::applyLocalCandidate(const std::filesystem::path& candidatePath,
                                                     const std::string& expectedSha256,
                                                     bool triggerRestart) const {
    std::error_code ec;
    if (!std::filesystem::exists(candidatePath, ec)) {
        return {false, false, "Candidate binary does not exist"};
    }

    const std::string expected = toLowerHex(expectedSha256);
    if (expected.size() != 64) {
        return {false, false, "Expected SHA-256 must be 64 hex characters"};
    }

    const std::string actual = computeFileSha256(candidatePath);
    if (actual.empty() || actual != expected) {
        return {false, false, "SHA-256 checksum mismatch"};
    }

    auto stagedPath = m_targetBinaryPath;
    stagedPath += ".new";
    auto backupPath = m_targetBinaryPath;
    backupPath += ".bak";

    std::filesystem::copy_file(
        candidatePath,
        stagedPath,
        std::filesystem::copy_options::overwrite_existing,
        ec);
    if (ec) {
        return {false, false, "Failed to stage new binary"};
    }

    if (::chmod(stagedPath.c_str(), 0755) != 0) {
        std::filesystem::remove(stagedPath, ec);
        return {false, false, "Failed to set executable permissions on staged binary"};
    }

    if (std::filesystem::exists(m_targetBinaryPath, ec)) {
        std::filesystem::copy_file(
            m_targetBinaryPath,
            backupPath,
            std::filesystem::copy_options::overwrite_existing,
            ec);
        if (ec) {
            std::filesystem::remove(stagedPath, ec);
            return {false, false, "Failed to back up existing binary"};
        }
    }

    std::filesystem::rename(stagedPath, m_targetBinaryPath, ec);
    if (ec) {
        std::filesystem::remove(stagedPath, ec);
        return {false, false, "Failed to atomically replace binary"};
    }

    if (triggerRestart) {
        const auto restartRes = m_runner.run({"systemctl", "restart", m_serviceName});
        if (restartRes.exitCode != 0) {
            return {false, true, "Binary replaced but systemctl restart failed: " + restartRes.output};
        }
    }

    return {true, true, {}};
}

SelfUpdater::Result SelfUpdater::downloadAndApply(const UpdateDirective& directive,
                                                  const std::string& currentVersion,
                                                  bool triggerRestart) const {
    if (directive.version.empty() || directive.version == currentVersion) {
        return {true, false, {}};
    }

    if (directive.downloadUrl.empty() || directive.sha256.empty()) {
        return {false, false, "Incomplete update directive"};
    }

    // Release binaries built before version stamping all report 0.1.0; skip when we already run the offered binary.
    const std::string runningSha = computeFileSha256(m_targetBinaryPath);
    if (!runningSha.empty() && runningSha == toLowerHex(directive.sha256)) {
        return {true, false, {}};
    }

    const auto schemePos = directive.downloadUrl.find("://");
    if (schemePos == std::string::npos) {
        return {false, false, "Invalid download URL"};
    }

    const auto pathPos = directive.downloadUrl.find('/', schemePos + 3);
    const std::string base = (pathPos == std::string::npos)
        ? directive.downloadUrl
        : directive.downloadUrl.substr(0, pathPos);
    const std::string path = (pathPos == std::string::npos)
        ? "/"
        : directive.downloadUrl.substr(pathPos);

    httplib::Client client(base);
    client.set_follow_location(true);
    client.set_connection_timeout(15, 0);
    client.set_read_timeout(60, 0);

    const auto response = client.Get(path);
    if (!response || response->status != 200) {
        return {false, false, "Failed to download agent update"};
    }

    auto downloadPath = m_targetBinaryPath;
    downloadPath += ".download";

    {
        std::ofstream out(downloadPath, std::ios::binary | std::ios::trunc);
        if (!out.is_open()) {
            return {false, false, "Failed to create temporary download file"};
        }
        out.write(response->body.data(), static_cast<std::streamsize>(response->body.size()));
        if (!out.good()) {
            return {false, false, "Failed to write downloaded binary"};
        }
    }

    const auto applyRes = applyLocalCandidate(downloadPath, directive.sha256, triggerRestart);
    std::error_code ec;
    std::filesystem::remove(downloadPath, ec);
    return applyRes;
}

std::string SelfUpdater::toLowerHex(std::string value) {
    std::transform(value.begin(), value.end(), value.begin(), [](unsigned char c) {
        return static_cast<char>(std::tolower(c));
    });
    return value;
}

} // namespace rueckgrat::agent
