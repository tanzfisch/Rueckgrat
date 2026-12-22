#include "stack_manager.h"

#include <algorithm>
#include <cctype>
#include <chrono>
#include <ctime>
#include <cerrno>
#include <fcntl.h>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <sstream>
#include <sys/stat.h>
#include <unistd.h>

#include <arpa/inet.h>
#include <memory>
#include <httplib.h>
#include <openssl/bio.h>
#include <openssl/evp.h>
#include <openssl/pem.h>
#include <openssl/rand.h>
#include <openssl/x509.h>
#include <openssl/x509v3.h>

#include "self_updater.h"

namespace rueckgrat::agent {

nlohmann::json StackManager::ContainerStatus::toJson() const {
    return nlohmann::json{
        {"name", name},
        {"service", service},
        {"state", state},
        {"health", health}
    };
}

StackManager::StackManager(std::filesystem::path dataDir, const CommandRunner& runner)
    : m_dataDir(std::move(dataDir)),
      m_stackDir(m_dataDir / "stack"),
      m_prevStackDir(m_dataDir / "stack.prev"),
      m_stagingDir(m_dataDir / "stack.staging"),
      m_srcRootDir(m_dataDir / "src"),
      m_runner(runner) {}

StackManager::~StackManager() {
    {
        std::lock_guard<std::mutex> lock(m_deployMutex);
        m_deployStop = true;
        m_pendingFiles.reset();
    }
    m_cancelHandle.cancel();
    m_deployCv.notify_all();
    if (m_deployThread.joinable()) {
        m_deployThread.join();
    }
}

nlohmann::json StackManager::DeployProgress::toJson() const {
    return nlohmann::json{
        {"state", state},
        {"target_revision", targetRevision},
        {"message", message},
        {"started_at", startedAt},
        {"log_tail", logTail},
        {"error", error},
        {"canceled_revision", canceledRevision}
    };
}

int StackManager::parseRevisionNumber(const std::string& revision) {
    if (revision.empty()) {
        return 0;
    }
    std::string digits = revision;
    if (digits.rfind("rev-", 0) == 0) {
        digits = digits.substr(4);
    }
    if (digits.empty()) {
        return 0;
    }
    for (const char c : digits) {
        if (!std::isdigit(static_cast<unsigned char>(c))) {
            return 0;
        }
    }
    try {
        const int val = std::stoi(digits);
        return val > 0 ? val : 0;
    } catch (const std::exception&) {
        return 0;
    }
}

int StackManager::getCanceledRevision() const {
    std::lock_guard<std::mutex> lock(m_deployMutex);
    return m_canceledRevision;
}

bool StackManager::isCancelRequested() const {
    return m_cancelHandle.isCanceled();
}

void StackManager::markProgressCanceled(const std::string& revision) {
    const int canceledRev = getCanceledRevision();
    std::lock_guard<std::mutex> lock(m_progressMutex);
    if (!m_partialLine.empty()) {
        pushDeployLine(m_partialLine);
        m_partialLine.clear();
    }
    if (!revision.empty()) {
        m_progress.targetRevision = revision;
    }
    m_progress.state = "canceled";
    m_progress.message = "Canceled by user";
    m_progress.error.clear();
    m_progress.canceledRevision = canceledRev;
}

bool StackManager::cancel(int revision) {
    bool canceledSomething = false;
    bool canceledQueuedOnly = false;
    std::string queuedRev;
    {
        std::lock_guard<std::mutex> lock(m_deployMutex);
        if (revision > 0) {
            m_canceledRevision = std::max(m_canceledRevision, revision);
        }
        if (m_pendingFiles.has_value()) {
            const int pendingRev = parseRevisionNumber(m_pendingFiles->revision);
            if (revision == 0 || (pendingRev > 0 && pendingRev <= revision)) {
                queuedRev = m_pendingFiles->revision;
                m_pendingFiles.reset();
                canceledSomething = true;
                if (!m_deployRunning) {
                    canceledQueuedOnly = true;
                }
            }
        }
        if (m_deployRunning) {
            const int runningRev = parseRevisionNumber(m_runningRevision);
            if (revision == 0 || (runningRev > 0 && runningRev <= revision)) {
                if (revision == 0 && runningRev > 0) {
                    m_canceledRevision = std::max(m_canceledRevision, runningRev);
                }
                m_cancelHandle.cancel();
                canceledSomething = true;
            }
        }
    }
    if (canceledQueuedOnly) {
        markProgressCanceled(queuedRev);
    }
    return canceledSomething;
}

void StackManager::requestApply(const StackFiles& files) {
    const int revNum = parseRevisionNumber(files.revision);
    {
        std::lock_guard<std::mutex> lock(m_deployMutex);
        if (revNum > 0 && revNum <= m_canceledRevision) {
            return;
        }
        // The same revision is already building or waiting: nothing new to do.
        const bool sameAsRunning = m_deployRunning && m_runningRevision == files.revision;
        if (!sameAsRunning) {
            // Newest request wins; a revision already waiting is replaced by its latest files.
            m_pendingFiles = files;
        }
        if (!m_deployThread.joinable()) {
            m_deployThread = std::thread(&StackManager::deployLoop, this);
        }
    }
    {
        std::lock_guard<std::mutex> lock(m_progressMutex);
        const bool active = m_progress.state == "queued" || m_progress.state == "downloading"
            || m_progress.state == "downloading_models" || m_progress.state == "extracting"
            || m_progress.state == "building" || m_progress.state == "starting";
        if (!active) {
            m_progress = DeployProgress{};
            m_progress.state = "queued";
            m_progress.targetRevision = files.revision;
            m_progress.message = "Queued for deployment";
            m_progress.startedAt = static_cast<int64_t>(std::time(nullptr));
            m_partialLine.clear();
        }
    }
    m_deployCv.notify_all();
}

void StackManager::deployLoop() {
    for (;;) {
        StackFiles files;
        {
            std::unique_lock<std::mutex> lock(m_deployMutex);
            m_deployCv.wait(lock, [this]() { return m_deployStop || m_pendingFiles.has_value(); });
            if (m_deployStop) {
                return;
            }
            files = std::move(*m_pendingFiles);
            m_pendingFiles.reset();
            const int revNum = parseRevisionNumber(files.revision);
            if (revNum > 0 && revNum <= m_canceledRevision) {
                continue;
            }
            m_deployRunning = true;
            m_runningRevision = files.revision;
            m_cancelHandle.reset();
        }

        const ApplyResult result = applyInternal(files);
        if (result.ok && m_appliedRevisionCallback) {
            m_appliedRevisionCallback(files.revision);
        }
        if (!result.ok && !result.canceled) {
            std::cerr << "[rueckgrat-agent] Stack apply of " << files.revision
                      << " failed: " << result.error << "\n";
        }

        std::lock_guard<std::mutex> lock(m_deployMutex);
        m_deployRunning = false;
        m_runningRevision.clear();
    }
}

void StackManager::setAppliedRevisionCallback(std::function<void(const std::string& revision)> callback) {
    m_appliedRevisionCallback = std::move(callback);
}

StackManager::DeployProgress StackManager::getDeployProgress() const {
    std::lock_guard<std::mutex> lock(m_progressMutex);
    DeployProgress progress = m_progress;
    if (!m_partialLine.empty() && progress.logTail.size() < 25) {
        progress.logTail.push_back(m_partialLine);
    }
    return progress;
}

bool StackManager::isDeployActive() const {
    const std::string state = getDeployProgress().state;
    return state == "queued" || state == "downloading" || state == "downloading_models"
        || state == "extracting" || state == "building" || state == "starting";
}

void StackManager::beginDeployProgress(const std::string& revision) {
    std::lock_guard<std::mutex> lock(m_progressMutex);
    const bool keepStart = m_progress.state == "queued" && m_progress.targetRevision == revision
        && m_progress.startedAt > 0;
    const int64_t startedAt = keepStart ? m_progress.startedAt : static_cast<int64_t>(std::time(nullptr));
    m_progress = DeployProgress{};
    m_progress.state = "building";
    m_progress.targetRevision = revision;
    m_progress.message = "Preparing stack files...";
    m_progress.startedAt = startedAt;
    m_partialLine.clear();
}

void StackManager::setDeployPhase(const std::string& state, const std::string& message) const {
    std::lock_guard<std::mutex> lock(m_progressMutex);
    m_progress.state = state;
    m_progress.message = message;
}

void StackManager::finishDeployProgress(const ApplyResult& result) {
    const int canceledRev = getCanceledRevision();
    std::lock_guard<std::mutex> lock(m_progressMutex);
    if (!m_partialLine.empty()) {
        pushDeployLine(m_partialLine);
        m_partialLine.clear();
    }
    m_progress.canceledRevision = canceledRev;
    if (result.ok) {
        m_progress.state = "done";
        m_progress.message = "Deployment finished";
        m_progress.error.clear();
    } else if (result.canceled) {
        m_progress.state = "canceled";
        m_progress.message = "Canceled by user";
        m_progress.error.clear();
    } else {
        m_progress.state = "failed";
        m_progress.message = result.rolledBack ? "Deployment failed, rolled back to previous stack"
                                               : "Deployment failed";
        m_progress.error = result.error;
    }
}

void StackManager::appendDeployOutput(const std::string& chunk) const {
    std::lock_guard<std::mutex> lock(m_progressMutex);
    for (const char c : chunk) {
        if (m_inEscape) {
            // Skip ANSI CSI sequences (ESC [ ... letter) emitted by docker build progress.
            if (m_escapeLength == 0 && c != '[') {
                m_inEscape = false;
            } else if (m_escapeLength > 0 && ((c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z'))) {
                m_inEscape = false;
            }
            ++m_escapeLength;
            continue;
        }
        if (c == '\033') {
            m_inEscape = true;
            m_escapeLength = 0;
            continue;
        }
        if (c == '\n' || c == '\r') {
            if (!m_partialLine.empty()) {
                pushDeployLine(m_partialLine);
                m_partialLine.clear();
            }
        } else if (c != '\033' && (static_cast<unsigned char>(c) >= 0x20 || c == '\t')) {
            if (m_partialLine.size() < 500) {
                m_partialLine.push_back(c);
            }
        }
    }
    trimDeployLog();
}

void StackManager::pushDeployLine(const std::string& line) const {
    // Docker build progress redraws lines; drop consecutive duplicates.
    if (!m_progress.logTail.empty() && m_progress.logTail.back() == line) {
        return;
    }
    m_progress.logTail.push_back(line);
    if (m_progress.state == "building"
        && (line.find(" Started") != std::string::npos || line.find(" Running") != std::string::npos
            || line.find("Starting") != std::string::npos)) {
        m_progress.state = "starting";
        m_progress.message = "Starting containers...";
    }
}

void StackManager::trimDeployLog() const {
    auto& lines = m_progress.logTail;
    while (lines.size() > 25) {
        lines.erase(lines.begin());
    }
    size_t total = 0;
    for (const auto& line : lines) {
        total += line.size() + 1;
    }
    while (lines.size() > 1 && total > 4096) {
        total -= lines.front().size() + 1;
        lines.erase(lines.begin());
    }
}

CommandRunner::Result StackManager::runDeployCommand(const std::vector<std::string>& args,
                                                     const std::filesystem::path& workingDir) const {
    return m_runner.runStreaming(
        args,
        workingDir,
        [this](const std::string& chunk) { appendDeployOutput(chunk); },
        &m_cancelHandle);
}

StackManager::ApplyResult StackManager::apply(const StackFiles& files) {
    const int revNum = parseRevisionNumber(files.revision);
    {
        std::lock_guard<std::mutex> lock(m_deployMutex);
        if (revNum > 0 && revNum <= m_canceledRevision) {
            ApplyResult canceledRes;
            canceledRes.canceled = true;
            return canceledRes;
        }
        m_deployRunning = true;
        m_runningRevision = files.revision;
        m_cancelHandle.reset();
    }
    ApplyResult result = applyInternal(files);
    {
        std::lock_guard<std::mutex> lock(m_deployMutex);
        m_deployRunning = false;
        m_runningRevision.clear();
    }
    return result;
}

StackManager::ApplyResult StackManager::applyInternal(const StackFiles& files) {
    std::lock_guard<std::mutex> applyLock(m_applyMutex);
    beginDeployProgress(files.revision);
    ApplyResult result = applyLocked(files);
    finishDeployProgress(result);
    return result;
}

StackManager::ApplyResult StackManager::applyLocked(const StackFiles& files) {
    ApplyResult result;
    if (files.composeYml.empty()) {
        result.error = "compose.yml must not be empty";
        return result;
    }

    for (const auto& [relPathStr, _] : files.extraFiles) {
        if (!isSafeRelativePath(std::filesystem::path(relPathStr))) {
            result.error = "Unsafe relative path in extraFiles: " + relPathStr;
            return result;
        }
    }

    if (isCancelRequested()) {
        result.canceled = true;
        return result;
    }

    std::string envFile = files.envFile;
    if (!files.sourceUrl.empty()) {
        if (isHttpUrl(files.sourceUrl)) {
            setDeployPhase("downloading", "Downloading source tarball...");
        } else {
            setDeployPhase("building", "Checking local source directory...");
        }
        const SourceResult source = prepareSource(files);
        if (source.canceled || isCancelRequested()) {
            result.canceled = true;
            return result;
        }
        if (!source.ok) {
            result.error = source.error;
            return result;
        }
        envFile = withSrcDirEnv(envFile, source.srcDir);
        result.output += "Using Rueckgrat source " + source.srcDir.string() + "\n";
    }

    if (!files.modelDownloads.empty()) {
        const ModelDownloadResult dlRes = downloadModels(files);
        if (dlRes.canceled || isCancelRequested()) {
            result.canceled = true;
            return result;
        }
        if (!dlRes.ok) {
            result.error = dlRes.error;
            return result;
        }
    }

    if (isCancelRequested()) {
        result.canceled = true;
        return result;
    }

    std::error_code ec;
    std::filesystem::remove_all(m_stagingDir, ec);
    std::filesystem::create_directories(m_stagingDir, ec);
    if (ec) {
        result.error = "Failed to create staging directory";
        return result;
    }

    if (!writeFileAtomic(m_stagingDir / "compose.yml", files.composeYml, 0644)) {
        std::filesystem::remove_all(m_stagingDir, ec);
        result.error = "Failed to write compose.yml";
        return result;
    }

    if (!envFile.empty()) {
        if (!writeFileAtomic(m_stagingDir / ".env", envFile, 0600)) {
            std::filesystem::remove_all(m_stagingDir, ec);
            result.error = "Failed to write .env";
            return result;
        }
    }

    for (const auto& [relPathStr, content] : files.extraFiles) {
        const auto target = m_stagingDir / relPathStr;
        const mode_t mode = (relPathStr.size() >= 4 && relPathStr.compare(relPathStr.size() - 4, 4, ".key") == 0)
            ? 0600
            : 0644;
        if (!writeFileAtomic(target, content, mode)) {
            std::filesystem::remove_all(m_stagingDir, ec);
            result.error = "Failed to write extra file: " + relPathStr;
            return result;
        }
    }

    const bool hadPrevious = std::filesystem::exists(m_stackDir, ec);
    if (hadPrevious) {
        std::filesystem::remove_all(m_prevStackDir, ec);
        std::filesystem::rename(m_stackDir, m_prevStackDir, ec);
        if (ec) {
            std::filesystem::remove_all(m_stagingDir, ec);
            result.error = "Failed to back up previous stack";
            return result;
        }
    }

    std::filesystem::rename(m_stagingDir, m_stackDir, ec);
    if (ec) {
        if (hadPrevious) {
            std::filesystem::rename(m_prevStackDir, m_stackDir, ec);
        }
        std::filesystem::remove_all(m_stagingDir, ec);
        result.error = "Failed to activate staged stack";
        return result;
    }

    const std::string composeFile = (m_stackDir / "compose.yml").string();

    if (isCancelRequested()) {
        if (hadPrevious && std::filesystem::exists(m_prevStackDir, ec)) {
            std::filesystem::remove_all(m_stackDir, ec);
            std::filesystem::rename(m_prevStackDir, m_stackDir, ec);
        }
        result.canceled = true;
        return result;
    }

    // Images are built locally from the Rueckgrat source; nothing is pulled.
    setDeployPhase("building", "Building and starting containers...");
    const auto upRes = runDeployCommand(
        {"docker", "compose", "-f", composeFile, "up", "-d", "--build", "--remove-orphans"}, m_stackDir);
    result.output += upRes.output;

    if (upRes.canceled || isCancelRequested()) {
        if (hadPrevious && std::filesystem::exists(m_prevStackDir, ec)) {
            std::filesystem::remove_all(m_stackDir, ec);
            std::filesystem::rename(m_prevStackDir, m_stackDir, ec);
        }
        result.canceled = true;
        return result;
    }

    if (upRes.exitCode != 0) {
        result.error = "docker compose up -d --build failed (exit " + std::to_string(upRes.exitCode) + ")";
        const std::string details = tail(upRes.output);
        if (!details.empty()) {
            result.error += ":\n" + details;
        }

        if (hadPrevious && std::filesystem::exists(m_prevStackDir, ec)) {
            std::filesystem::remove_all(m_stackDir, ec);
            std::filesystem::rename(m_prevStackDir, m_stackDir, ec);
            if (!ec) {
                setDeployPhase("building", "Build failed, rolling back to previous stack...");
                const auto rbRes = runDeployCommand(
                    {"docker", "compose", "-f", composeFile, "up", "-d", "--build", "--remove-orphans"},
                    m_stackDir);
                result.output += rbRes.output;
                result.rolledBack = (rbRes.exitCode == 0);
            }
        }
        return result;
    }

    result.ok = true;
    return result;
}

std::vector<StackManager::ContainerStatus> StackManager::getContainerStatuses() const {
    std::vector<ContainerStatus> statuses;
    std::error_code ec;
    const auto composePath = m_stackDir / "compose.yml";
    if (!std::filesystem::exists(composePath, ec)) {
        return statuses;
    }

    const auto res = m_runner.run(
        {"docker", "compose", "-f", composePath.string(), "ps", "--format", "json"},
        m_stackDir);
    if (res.exitCode != 0 || res.output.empty()) {
        return statuses;
    }

    auto parseEntry = [&](const nlohmann::json& obj) {
        if (!obj.is_object()) {
            return;
        }
        ContainerStatus status;
        status.name = obj.value("Name", std::string{});
        status.service = obj.value("Service", std::string{});
        status.state = obj.value("State", std::string{});
        status.health = obj.value("Health", std::string{});
        statuses.push_back(std::move(status));
    };

    try {
        const auto parsed = nlohmann::json::parse(res.output);
        if (parsed.is_array()) {
            for (const auto& item : parsed) {
                parseEntry(item);
            }
            return statuses;
        }
        if (parsed.is_object()) {
            parseEntry(parsed);
            return statuses;
        }
    } catch (const std::exception&) {
        // Docker Compose v2 emits NDJSON (one object per line)
    }

    std::istringstream lines(res.output);
    std::string line;
    while (std::getline(lines, line)) {
        if (line.empty()) {
            continue;
        }
        try {
            parseEntry(nlohmann::json::parse(line));
        } catch (const std::exception&) {
            continue;
        }
    }

    return statuses;
}

const std::filesystem::path& StackManager::getStackDir() const {
    return m_stackDir;
}

const std::filesystem::path& StackManager::getPrevStackDir() const {
    return m_prevStackDir;
}

StackManager::SourceResult StackManager::prepareSource(const StackFiles& files) const {
    if (isHttpUrl(files.sourceUrl)) {
        return downloadAndExtractSource(files);
    }

    SourceResult result;
    std::error_code ec;
    const std::filesystem::path localPath(files.sourceUrl);
    if (!std::filesystem::is_directory(localPath, ec)) {
        result.error = "Source path is not a directory: " + files.sourceUrl;
        return result;
    }
    if (!std::filesystem::exists(localPath / "rueckgrat" / "hub" / "Dockerfile", ec)) {
        result.error = "Source path does not look like a Rueckgrat checkout (missing rueckgrat/hub/Dockerfile): "
            + files.sourceUrl;
        return result;
    }

    result.ok = true;
    result.srcDir = std::filesystem::weakly_canonical(localPath, ec);
    if (ec) {
        result.srcDir = std::filesystem::absolute(localPath);
    }
    return result;
}

StackManager::SourceResult StackManager::downloadAndExtractSource(const StackFiles& files) const {
    SourceResult result;

    // Follow redirects manually because cpp-httplib's built-in redirect handler
    // decodes percent-encoded characters (turning %23 into '#' and triggering HTTP 400).
    std::string currentUrl = files.sourceUrl;
    httplib::Result response;
    constexpr int kMaxRedirects = 10;
    for (int hop = 0; hop <= kMaxRedirects; ++hop) {
        const auto schemePos = currentUrl.find("://");
        if (schemePos == std::string::npos) {
            result.error = "Invalid source archive URL: " + currentUrl;
            return result;
        }
        const auto pathPos = currentUrl.find('/', schemePos + 3);
        const std::string base = (pathPos == std::string::npos)
            ? currentUrl
            : currentUrl.substr(0, pathPos);
        const std::string path = (pathPos == std::string::npos) ? "/" : currentUrl.substr(pathPos);

        httplib::Client client(base);
        client.set_follow_location(false);
        client.set_connection_timeout(15, 0);
        client.set_read_timeout(300, 0);

        std::string body;
        uint64_t receivedBytes = 0;
        auto lastReport = std::chrono::steady_clock::now();
        if (isCancelRequested()) {
            result.canceled = true;
            return result;
        }
        response = client.Get(path, [&](const char* data, size_t length) {
            if (isCancelRequested()) {
                return false;
            }
            body.append(data, length);
            receivedBytes += length;
            const auto now = std::chrono::steady_clock::now();
            if (now - lastReport >= std::chrono::milliseconds(500)) {
                lastReport = now;
                std::ostringstream msg;
                msg << "Downloading source tarball... " << std::fixed << std::setprecision(1)
                    << (static_cast<double>(receivedBytes) / (1024.0 * 1024.0)) << " MB";
                setDeployPhase("downloading", msg.str());
            }
            return true;
        });
        if (response) {
            response->body = std::move(body);
        }
        if (isCancelRequested()) {
            result.canceled = true;
            return result;
        }
        if (!response) {
            result.error = "Failed to download source archive " + files.sourceUrl + ": "
                + httplib::to_string(response.error());
            return result;
        }

        const int status = response->status;
        const bool isRedirect = (status == 301 || status == 302 || status == 303
                                 || status == 307 || status == 308);
        if (!isRedirect) {
            break;
        }
        if (hop == kMaxRedirects) {
            result.error = "Failed to download source archive " + files.sourceUrl + ": too many redirects";
            return result;
        }
        const std::string location = response->get_header_value("Location");
        if (location.empty()) {
            break;
        }
        if (isHttpUrl(location)) {
            currentUrl = location;
        } else if (!location.empty() && location[0] == '/') {
            currentUrl = base + location;
        } else {
            currentUrl = base + "/" + location;
        }
    }

    if (response->status != 200) {
        result.error = "Failed to download source archive " + files.sourceUrl + ": HTTP "
            + std::to_string(response->status);
        return result;
    }

    std::error_code ec;
    const std::string dirName = safeDirName(files.revision.empty() ? std::string("current") : files.revision);
    const auto destDir = m_srcRootDir / dirName;
    const auto stagingDir = m_srcRootDir / (dirName + ".staging");
    const auto archivePath = m_srcRootDir / (dirName + ".tar.gz");

    std::filesystem::create_directories(m_srcRootDir, ec);
    if (ec) {
        result.error = "Failed to create source directory " + m_srcRootDir.string();
        return result;
    }

    {
        std::ofstream out(archivePath, std::ios::binary | std::ios::trunc);
        if (!out.is_open()) {
            result.error = "Failed to write source archive " + archivePath.string();
            return result;
        }
        out.write(response->body.data(), static_cast<std::streamsize>(response->body.size()));
        if (!out.good()) {
            result.error = "Failed to write source archive " + archivePath.string();
            return result;
        }
    }

    if (!files.sourceSha256.empty()) {
        std::string expected = files.sourceSha256;
        std::transform(expected.begin(), expected.end(), expected.begin(), [](unsigned char c) {
            return static_cast<char>(std::tolower(c));
        });
        const std::string actual = SelfUpdater::computeFileSha256(archivePath);
        if (actual.empty() || actual != expected) {
            std::filesystem::remove(archivePath, ec);
            result.error = "Source archive SHA-256 mismatch (expected " + expected + ", got " + actual + ")";
            return result;
        }
    }

    std::filesystem::remove_all(stagingDir, ec);
    std::filesystem::create_directories(stagingDir, ec);
    if (isCancelRequested()) {
        std::filesystem::remove(archivePath, ec);
        std::filesystem::remove_all(stagingDir, ec);
        result.canceled = true;
        return result;
    }
    setDeployPhase("extracting", "Extracting source tarball...");
    const auto tarRes = runDeployCommand(
        {"tar", "-xzf", archivePath.string(), "-C", stagingDir.string(), "--strip-components=1"});
    std::filesystem::remove(archivePath, ec);
    if (tarRes.canceled || isCancelRequested()) {
        std::filesystem::remove_all(stagingDir, ec);
        result.canceled = true;
        return result;
    }
    if (tarRes.exitCode != 0) {
        std::filesystem::remove_all(stagingDir, ec);
        result.error = "Failed to extract source archive (exit " + std::to_string(tarRes.exitCode) + ")";
        const std::string details = tail(tarRes.output);
        if (!details.empty()) {
            result.error += ":\n" + details;
        }
        return result;
    }

    if (!std::filesystem::exists(stagingDir / "rueckgrat" / "hub" / "Dockerfile", ec)) {
        std::filesystem::remove_all(stagingDir, ec);
        result.error = "Extracted source archive does not look like Rueckgrat (missing rueckgrat/hub/Dockerfile)";
        return result;
    }

    std::filesystem::remove_all(destDir, ec);
    std::filesystem::rename(stagingDir, destDir, ec);
    if (ec) {
        std::filesystem::remove_all(stagingDir, ec);
        result.error = "Failed to activate extracted source " + destDir.string();
        return result;
    }

    result.ok = true;
    result.srcDir = destDir;
    return result;
}

namespace {
bool isIpLiteral(const std::string& host) {
    struct in_addr v4 {};
    struct in6_addr v6 {};
    return inet_pton(AF_INET, host.c_str(), &v4) == 1 || inet_pton(AF_INET6, host.c_str(), &v6) == 1;
}

std::string extractUrlHost(const std::string& url) {
    if (url.empty()) {
        return "";
    }
    std::string rest = url;
    const auto schemePos = rest.find("://");
    if (schemePos != std::string::npos) {
        rest = rest.substr(schemePos + 3);
    }
    const auto slashPos = rest.find('/');
    if (slashPos != std::string::npos) {
        rest = rest.substr(0, slashPos);
    }
    const auto atPos = rest.rfind('@');
    if (atPos != std::string::npos) {
        rest = rest.substr(atPos + 1);
    }
    if (!rest.empty() && rest.front() == '[') {
        const auto closePos = rest.find(']');
        return closePos == std::string::npos ? "" : rest.substr(1, closePos - 1);
    }
    const auto colonPos = rest.find(':');
    if (colonPos != std::string::npos) {
        rest = rest.substr(0, colonPos);
    }
    return rest;
}

bool generateSelfSignedCaddyCert(const std::vector<std::string>& hosts,
                                 std::string& certPem,
                                 std::string& keyPem) {
    using EvpKeyPtr = std::unique_ptr<EVP_PKEY, decltype(&EVP_PKEY_free)>;
    using X509Ptr = std::unique_ptr<X509, decltype(&X509_free)>;
    using BioPtr = std::unique_ptr<BIO, decltype(&BIO_free)>;
    using ExtPtr = std::unique_ptr<X509_EXTENSION, decltype(&X509_EXTENSION_free)>;

    EvpKeyPtr key(EVP_RSA_gen(2048), &EVP_PKEY_free);
    if (!key) {
        return false;
    }
    X509Ptr cert(X509_new(), &X509_free);
    if (!cert) {
        return false;
    }
    X509_set_version(cert.get(), 2);
    unsigned long serial = 1;
    RAND_bytes(reinterpret_cast<unsigned char*>(&serial), sizeof(serial));
    serial &= 0x7FFFFFFFUL;
    if (serial == 0) {
        serial = 1;
    }
    ASN1_INTEGER_set(X509_get_serialNumber(cert.get()), static_cast<long>(serial));
    X509_gmtime_adj(X509_getm_notBefore(cert.get()), 0);
    X509_gmtime_adj(X509_getm_notAfter(cert.get()), 10L * 365L * 24L * 3600L);
    if (X509_set_pubkey(cert.get(), key.get()) != 1) {
        return false;
    }
    X509_NAME* name = X509_get_subject_name(cert.get());
    const std::string cn = hosts.empty() ? "rueckgrat.hub" : hosts.front();
    X509_NAME_add_entry_by_txt(
        name, "CN", MBSTRING_ASC,
        reinterpret_cast<const unsigned char*>(cn.c_str()), -1, -1, 0);
    X509_set_issuer_name(cert.get(), name);

    std::string san;
    for (const auto& host : hosts) {
        if (host.empty()) {
            continue;
        }
        if (!san.empty()) {
            san += ",";
        }
        san += (isIpLiteral(host) ? "IP:" : "DNS:") + host;
    }
    if (!san.empty()) {
        X509V3_CTX ctx;
        X509V3_set_ctx_nodb(&ctx);
        X509V3_set_ctx(&ctx, cert.get(), cert.get(), nullptr, nullptr, 0);
        ExtPtr ext(X509V3_EXT_conf_nid(nullptr, &ctx, NID_subject_alt_name, san.c_str()),
                   &X509_EXTENSION_free);
        if (!ext || X509_add_ext(cert.get(), ext.get(), -1) != 1) {
            return false;
        }
    }
    if (X509_sign(cert.get(), key.get(), EVP_sha256()) == 0) {
        return false;
    }

    BioPtr certBio(BIO_new(BIO_s_mem()), &BIO_free);
    BioPtr keyBio(BIO_new(BIO_s_mem()), &BIO_free);
    if (!certBio || !keyBio) {
        return false;
    }
    if (PEM_write_bio_X509(certBio.get(), cert.get()) != 1 ||
        PEM_write_bio_PrivateKey(keyBio.get(), key.get(), nullptr, nullptr, 0, nullptr, nullptr) != 1) {
        return false;
    }
    char* certData = nullptr;
    const long certLen = BIO_get_mem_data(certBio.get(), &certData);
    char* keyData = nullptr;
    const long keyLen = BIO_get_mem_data(keyBio.get(), &keyData);
    if (certLen <= 0 || keyLen <= 0 || !certData || !keyData) {
        return false;
    }
    certPem.assign(certData, static_cast<size_t>(certLen));
    keyPem.assign(keyData, static_cast<size_t>(keyLen));
    return true;
}
}  // namespace

StackManager::StackFiles StackManager::buildDefaultHubStack(const std::string& clusterName,
                                                            const std::string& sourceUrl,
                                                            const std::string& clusterId,
                                                            const std::string& hubNodeId,
                                                            const std::string& hubAgentToken,
                                                            const std::string& hubHostname,
                                                            const std::string& hubUrl) {
    StackFiles files;
    files.revision = "bootstrap-1";
    files.sourceUrl = sourceUrl.empty() ? std::string(kDefaultSourceUrl) : sourceUrl;
    files.envFile =
        "RUECKGRAT_CLUSTER_NAME=" + clusterName + "\n"
        "RUECKGRAT_CLUSTER_ID=" + clusterId + "\n"
        "RUECKGRAT_HUB_NODE_ID=" + hubNodeId + "\n"
        "RUECKGRAT_HUB_AGENT_TOKEN=" + hubAgentToken + "\n"
        "RUECKGRAT_HUB_HOSTNAME=" + hubHostname + "\n"
        "RUECKGRAT_HUB_URL=" + hubUrl + "\n"
        "HUB_PORT=14223\n"
        "CADDY_HTTP_PORT=80\n"
        "CADDY_HTTPS_PORT=443\n"
        "SIGNUP_MODE=invite\n";

    // Built locally from the Rueckgrat source (${RUECKGRAT_SRC_DIR}), mirroring hub & caddy in
    // rueckgrat/compose.yml. /hub/config comes from ./config next to this compose file.
    files.composeYml =
        "services:\n"
        "  caddy:\n"
        "    container_name: rueckgrat_caddy\n"
        "    image: caddy:latest\n"
        "    ports:\n"
        "      - \"${CADDY_HTTP_PORT:-80}:80\"\n"
        "      - \"${CADDY_HTTPS_PORT:-443}:443\"\n"
        "      - \"127.0.0.1:2019:2019\"\n"
        "    volumes:\n"
        "      - ./caddy/Caddyfile:/etc/caddy/Caddyfile:ro\n"
        "      - ./caddy/certs:/etc/caddy/certs:ro\n"
        "      - caddy_data:/data\n"
        "      - caddy_config:/config\n"
        "    environment:\n"
        "      HUB_PORT: ${HUB_PORT:-14223}\n"
        "    depends_on:\n"
        "      - hub\n"
        "    restart: unless-stopped\n"
        "  hub:\n"
        "    container_name: rueckgrat_hub\n"
        "    build:\n"
        "      context: ${RUECKGRAT_SRC_DIR}/rueckgrat/hub\n"
        "      dockerfile: Dockerfile\n"
        "    ports:\n"
        "      - \"${HUB_PORT:-14223}:${HUB_PORT:-14223}\"\n"
        "    volumes:\n"
        "      - hub_db:/hub/db\n"
        "      - hub_images:/hub/images\n"
        "      - hub_voices:/hub/voices\n"
        "      - hub_files:/hub/files\n"
        "      - hub_smb:/hub/smb\n"
        "      - ${RUECKGRAT_SRC_DIR}/characters:/hub/characters:ro\n"
        "      - ${RUECKGRAT_SRC_DIR}/changelog.md:/hub/changelog.md:ro\n"
        "      - ./config:/hub/config\n"
        "      - ${RUECKGRAT_SRC_DIR}/rueckgrat/client_common/rueckgrat_client/common:/hub/app/common\n"
        "      - ${RUECKGRAT_SRC_DIR}/rueckgrat/node/data/registry.json:/app/data/registry.json:ro\n"
        "      - ${HOST_MODELS_DIR:-/var/lib/Rueckgrat/models}:/hub/models\n"
        "      - /var/run/docker.sock:/var/run/docker.sock\n"
        "    environment:\n"
        "      SIGNUP_MODE: ${SIGNUP_MODE:-invite}\n"
        "      HUB_PORT: ${HUB_PORT:-14223}\n"
        "      RUECKGRAT_CLUSTER_NAME: ${RUECKGRAT_CLUSTER_NAME}\n"
        "      RUECKGRAT_CLUSTER_ID: ${RUECKGRAT_CLUSTER_ID:-}\n"
        "      RUECKGRAT_HUB_NODE_ID: ${RUECKGRAT_HUB_NODE_ID:-}\n"
        "      RUECKGRAT_HUB_AGENT_TOKEN: ${RUECKGRAT_HUB_AGENT_TOKEN:-}\n"
        "      RUECKGRAT_HUB_HOSTNAME: ${RUECKGRAT_HUB_HOSTNAME:-}\n"
        "      RUECKGRAT_HUB_URL: ${RUECKGRAT_HUB_URL:-}\n"
        "    extra_hosts:\n"
        "      - \"host.docker.internal:host-gateway\"\n"
        "    restart: unless-stopped\n"
        "    stdin_open: true\n"
        "    tty: true\n"
        "volumes:\n"
        "  caddy_data:\n"
        "  caddy_config:\n"
        "  hub_db:\n"
        "  hub_images:\n"
        "  hub_voices:\n"
        "  hub_files:\n"
        "  hub_smb:\n";

    std::vector<std::string> caddyHosts = {"rueckgrat.hub", "localhost", "127.0.0.1"};
    auto addUniqueHost = [&caddyHosts](const std::string& candidate) {
        if (candidate.empty()) {
            return;
        }
        if (std::find(caddyHosts.begin(), caddyHosts.end(), candidate) == caddyHosts.end()) {
            caddyHosts.push_back(candidate);
        }
    };
    addUniqueHost(extractUrlHost(hubUrl));
    addUniqueHost(hubHostname);

    std::string siteList;
    for (const auto& host : caddyHosts) {
        if (!siteList.empty()) {
            siteList += ", ";
        }
        siteList += host;
    }

    files.extraFiles["caddy/Caddyfile"] =
        "{\n"
        "    admin 0.0.0.0:2019 {\n"
        "        origins http://localhost:2019\n"
        "    }\n"
        "}\n\n"
        + siteList + " {\n"
        "    reverse_proxy /ws* http://hub:{$HUB_PORT} {\n"
        "        header_up Host {host}\n"
        "        header_up X-Real-IP {remote_host}\n"
        "        header_up X-Forwarded-For {remote_host}\n"
        "        header_up X-Forwarded-Proto {scheme}\n"
        "    }\n\n"
        "    tls /etc/caddy/certs/rueckgrat-caddy.cert /etc/caddy/certs/rueckgrat-caddy.key\n"
        "    reverse_proxy http://hub:{$HUB_PORT}\n"
        "}\n";

    std::string certPem;
    std::string keyPem;
    if (generateSelfSignedCaddyCert(caddyHosts, certPem, keyPem)) {
        files.extraFiles["caddy/certs/rueckgrat-caddy.cert"] = certPem;
        files.extraFiles["caddy/certs/rueckgrat-caddy.key"] = keyPem;
    }

    // A fresh install has no infrastructure.json in the source tree (it is not in git).
    files.extraFiles["config/infrastructure.json"] =
        "{\n"
        "  \"hosts\": [\n"
        "    {\n"
        "      \"addr\": \"host.docker.internal\",\n"
        "      \"hub\": {\n"
        "        \"port\": 14223,\n"
        "        \"signup_mode\": \"invite\"\n"
        "      }\n"
        "    }\n"
        "  ]\n"
        "}\n";
    return files;
}

bool StackManager::isHttpUrl(const std::string& value) {
    return value.rfind("http://", 0) == 0 || value.rfind("https://", 0) == 0;
}

std::string StackManager::safeDirName(const std::string& value) {
    std::string name;
    for (unsigned char c : value) {
        if (std::isalnum(c) || c == '-' || c == '_' || c == '.') {
            name.push_back(static_cast<char>(c));
        } else {
            name.push_back('_');
        }
    }
    if (name.empty() || name == "." || name == "..") {
        return "current";
    }
    return name;
}

std::string StackManager::withSrcDirEnv(const std::string& envFile, const std::filesystem::path& srcDir) {
    std::string result;
    std::istringstream lines(envFile);
    std::string line;
    while (std::getline(lines, line)) {
        const auto first = line.find_first_not_of(" \t");
        if (first != std::string::npos && line.compare(first, 18, "RUECKGRAT_SRC_DIR=") == 0) {
            continue;
        }
        result += line + "\n";
    }

    std::string quoted;
    quoted.push_back('"');
    for (char c : srcDir.string()) {
        if (c == '"' || c == '\\' || c == '$' || c == '`') {
            quoted.push_back('\\');
        }
        quoted.push_back(c);
    }
    quoted.push_back('"');
    result += "RUECKGRAT_SRC_DIR=" + quoted + "\n";
    return result;
}

std::string StackManager::tail(const std::string& text, size_t maxChars) {
    std::string trimmed = text;
    while (!trimmed.empty() && (trimmed.back() == '\n' || trimmed.back() == '\r')) {
        trimmed.pop_back();
    }
    if (trimmed.size() <= maxChars) {
        return trimmed;
    }
    return "..." + trimmed.substr(trimmed.size() - maxChars);
}

bool StackManager::isSafeModelsDir(const std::filesystem::path& modelsDir) {
    if (modelsDir.empty() || !modelsDir.is_absolute()) {
        return false;
    }
    int componentCount = 0;
    for (const auto& part : modelsDir) {
        const std::string s = part.string();
        if (s == "/" || s.empty()) {
            continue;
        }
        if (s == "." || s == "..") {
            return false;
        }
        ++componentCount;
    }
    return componentCount > 0;
}

bool StackManager::resolveModelTarget(const std::filesystem::path& modelsDir,
                                      const std::filesystem::path& relPath,
                                      std::filesystem::path& outTarget) {
    if (!isSafeModelsDir(modelsDir) || !isSafeRelativePath(relPath)) {
        return false;
    }
    const std::filesystem::path baseNorm = modelsDir.lexically_normal();
    const std::filesystem::path targetNorm = (baseNorm / relPath).lexically_normal();
    auto baseIt = baseNorm.begin();
    auto targetIt = targetNorm.begin();
    for (; baseIt != baseNorm.end(); ++baseIt, ++targetIt) {
        if (baseIt->empty()) {
            continue;
        }
        if (targetIt == targetNorm.end() || *baseIt != *targetIt) {
            return false;
        }
    }
    if (targetIt == targetNorm.end()) {
        return false;
    }
    outTarget = targetNorm;
    return true;
}

std::string StackManager::formatByteSize(uintmax_t bytes) {
    std::ostringstream oss;
    oss << std::fixed << std::setprecision(1);
    constexpr double kKb = 1024.0;
    constexpr double kMb = kKb * 1024.0;
    constexpr double kGb = kMb * 1024.0;
    if (static_cast<double>(bytes) >= kGb) {
        oss << (static_cast<double>(bytes) / kGb) << " GB";
    } else if (static_cast<double>(bytes) >= kMb) {
        oss << (static_cast<double>(bytes) / kMb) << " MB";
    } else if (static_cast<double>(bytes) >= kKb) {
        oss << (static_cast<double>(bytes) / kKb) << " KB";
    } else {
        oss << bytes << " B";
    }
    return oss.str();
}

StackManager::ModelDownloadResult StackManager::downloadModels(const StackFiles& files) const {
    ModelDownloadResult result;
    const std::filesystem::path modelsDir(files.modelsDir);
    if (!isSafeModelsDir(modelsDir)) {
        result.error = "Invalid models directory: " + files.modelsDir;
        return result;
    }

    // Validate all targets up front before touching disk or starting downloads.
    std::vector<std::filesystem::path> targets;
    targets.reserve(files.modelDownloads.size());
    for (const auto& item : files.modelDownloads) {
        std::filesystem::path target;
        if (!resolveModelTarget(modelsDir, std::filesystem::path(item.relPath), target)) {
            result.error = "Unsafe model relative path: " + item.relPath;
            return result;
        }
        targets.push_back(std::move(target));
    }

    std::error_code ec;
    std::filesystem::create_directories(modelsDir, ec);
    if (ec) {
        result.error = "Failed to create models directory " + modelsDir.string() + ": " + ec.message();
        return result;
    }

    // Write optional HF auth header to a 0600 temp curl config file (never in argv or logs).
    struct ScopedTempFile {
        std::filesystem::path path;
        ~ScopedTempFile() {
            if (!path.empty()) {
                std::error_code removeEc;
                std::filesystem::remove(path, removeEc);
            }
        }
    } hfConfigGuard;

    const bool needsHfConfig = !files.hfToken.empty() && std::any_of(
        files.modelDownloads.begin(), files.modelDownloads.end(),
        [](const ModelDownload& dl) { return dl.useHfAuth; });
    if (needsHfConfig) {
        for (const char c : files.hfToken) {
            if (static_cast<unsigned char>(c) < 0x20 || c == '"' || c == '\\') {
                result.error = "HF token contains invalid characters";
                return result;
            }
        }
        std::filesystem::create_directories(m_dataDir, ec);
        if (ec) {
            result.error = "Failed to create agent data directory for HF auth config";
            return result;
        }
        const auto cfgPath = m_dataDir / (".hf-curl-" + std::to_string(::getpid()) + ".cfg");
        const std::string cfgContents = "header = \"Authorization: Bearer " + files.hfToken + "\"\n";
        if (!writeFileAtomic(cfgPath, cfgContents, 0600)) {
            result.error = "Failed to write temporary HF auth config";
            return result;
        }
        hfConfigGuard.path = cfgPath;
    }

    const size_t total = files.modelDownloads.size();
    setDeployPhase("downloading_models", "Checking " + std::to_string(total) + " model file(s)...");

    for (size_t idx = 0; idx < total; ++idx) {
        if (isCancelRequested()) {
            result.canceled = true;
            return result;
        }
        const auto& item = files.modelDownloads[idx];
        const auto& target = targets[idx];
        const std::string label = item.modelId.empty() ? target.filename().string() : item.modelId;
        const std::string counter = "(" + std::to_string(idx + 1) + "/" + std::to_string(total) + ")";

        std::error_code statEc;
        if (std::filesystem::exists(target, statEc) && !statEc
            && std::filesystem::is_regular_file(target, statEc) && !statEc) {
            const auto existingSize = std::filesystem::file_size(target, statEc);
            if (!statEc && existingSize > 0) {
                appendDeployOutput("Already present: " + item.relPath + "\n");
                setDeployPhase("downloading_models", "Downloading " + label + " " + counter + ": already present");
                continue;
            }
        }

        std::filesystem::create_directories(target.parent_path(), ec);
        if (ec) {
            result.error = "Failed to create directory for model file " + item.relPath + ": " + ec.message();
            return result;
        }

        const std::filesystem::path partPath(target.string() + ".part");
        setDeployPhase("downloading_models", "Downloading " + label + " " + counter + "...");

        std::vector<std::string> curlArgs = {
            "curl", "-fSL", "-sS", "-C", "-",
            "--connect-timeout", "30",
            "--retry", "3",
            "--retry-delay", "5",
            "-o", partPath.string()
        };
        if (item.useHfAuth && !hfConfigGuard.path.empty()) {
            curlArgs.push_back("-K");
            curlArgs.push_back(hfConfigGuard.path.string());
        }
        curlArgs.push_back(item.url);

        // Poll .part file size every 500ms so DeployProgress.message shows live MB downloaded.
        std::mutex pollMutex;
        std::condition_variable pollCv;
        bool curlDone = false;
        std::thread progressThread([&]() {
            std::unique_lock<std::mutex> lock(pollMutex);
            while (!pollCv.wait_for(lock, std::chrono::milliseconds(500), [&]() { return curlDone; })) {
                std::error_code sizeEc;
                const auto bytes = std::filesystem::file_size(partPath, sizeEc);
                if (!sizeEc && bytes > 0) {
                    setDeployPhase("downloading_models",
                                   "Downloading " + label + " " + counter + ": " + formatByteSize(bytes));
                }
            }
        });

        const auto curlRes = runDeployCommand(curlArgs);

        {
            std::lock_guard<std::mutex> lock(pollMutex);
            curlDone = true;
        }
        pollCv.notify_all();
        if (progressThread.joinable()) {
            progressThread.join();
        }

        if (curlRes.canceled || isCancelRequested()) {
            // Keep partPath and completed files on disk so a future deploy resumes with -C -.
            result.canceled = true;
            return result;
        }

        if (curlRes.exitCode != 0) {
            // Keep partPath on disk so the next deploy resumes with -C -.
            result.error = "Failed to download model " + label + " (" + item.relPath
                + "): curl exited " + std::to_string(curlRes.exitCode);
            const std::string details = tail(curlRes.output);
            if (!details.empty()) {
                result.error += ":\n" + details;
            }
            return result;
        }

        std::error_code partEc;
        const auto finalSize = std::filesystem::file_size(partPath, partEc);
        if (partEc || finalSize == 0) {
            std::filesystem::remove(partPath, partEc);
            result.error = "Downloaded model file is empty: " + item.relPath;
            return result;
        }

        std::filesystem::rename(partPath, target, ec);
        if (ec) {
            result.error = "Failed to finalize model file " + item.relPath + ": " + ec.message();
            return result;
        }

        appendDeployOutput("Downloaded: " + item.relPath + " (" + formatByteSize(finalSize) + ")\n");
    }

    result.ok = true;
    return result;
}

bool StackManager::isSafeRelativePath(const std::filesystem::path& relPath) {
    if (relPath.empty() || relPath.is_absolute()) {
        return false;
    }
    for (const auto& part : relPath) {
        if (part == "..") {
            return false;
        }
    }
    return true;
}

bool StackManager::writeFileAtomic(const std::filesystem::path& path,
                                   const std::string& contents,
                                   mode_t mode) {
    std::error_code ec;
    if (path.has_parent_path()) {
        std::filesystem::create_directories(path.parent_path(), ec);
        if (ec) {
            return false;
        }
    }

    auto tmpPath = path;
    tmpPath += ".tmp";

    const int fd = ::open(tmpPath.c_str(), O_WRONLY | O_CREAT | O_TRUNC, mode);
    if (fd < 0) {
        return false;
    }

    const char* ptr = contents.data();
    size_t remaining = contents.size();
    while (remaining > 0) {
        const ssize_t written = ::write(fd, ptr, remaining);
        if (written < 0) {
            if (errno == EINTR) {
                continue;
            }
            ::close(fd);
            std::filesystem::remove(tmpPath, ec);
            return false;
        }
        ptr += written;
        remaining -= static_cast<size_t>(written);
    }

    if (::fsync(fd) != 0 || ::close(fd) != 0) {
        std::filesystem::remove(tmpPath, ec);
        return false;
    }

    std::filesystem::rename(tmpPath, path, ec);
    if (ec) {
        std::filesystem::remove(tmpPath, ec);
        return false;
    }
    return true;
}

} // namespace rueckgrat::agent
