#include "stack_manager.h"

#include <algorithm>
#include <cctype>
#include <cmath>
#include <chrono>
#include <ctime>
#include <cerrno>
#include <fcntl.h>
#include <grp.h>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <iterator>
#include <sstream>
#include <sys/stat.h>
#include <unistd.h>

#include <arpa/inet.h>
#include <array>
#include <memory>
#include <netdb.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <httplib.h>
#include <openssl/bio.h>
#include <openssl/evp.h>
#include <openssl/pem.h>
#include <openssl/rand.h>
#include <openssl/ssl.h>
#include <openssl/x509.h>
#include <openssl/x509v3.h>

#include "node_identity.h"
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

StackManager::StackManager(std::filesystem::path dataDir,
                           const CommandRunner& runner,
                           const AgentState* state)
    : m_dataDir(std::move(dataDir)),
      m_stackDir(m_dataDir / "stack"),
      m_prevStackDir(m_dataDir / "stack.prev"),
      m_stagingDir(m_dataDir / "stack.staging"),
      m_srcRootDir(m_dataDir / "src"),
      m_runner(runner),
      m_state(state) {}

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
        {"canceled_revision", canceledRevision},
        {"progress_bytes", progressTotalBytes > 0 ? progressBytes : 0},
        {"progress_total_bytes", progressTotalBytes},
        {"progress_pct", getProgressPct()},
        {"progress_speed_bps", progressTotalBytes > 0 ? progressSpeedBps : 0.0}
    };
}

double StackManager::DeployProgress::getProgressPct() const {
    if (progressTotalBytes == 0) {
        return -1.0;
    }
    const double pct = 100.0 * static_cast<double>(std::min(progressBytes, progressTotalBytes))
        / static_cast<double>(progressTotalBytes);
    return std::round(pct * 10.0) / 10.0;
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
    m_progress.progressBytes = 0;
    m_progress.progressTotalBytes = 0;
    m_progress.progressSpeedBps = 0.0;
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
    setDeployDownloadProgress(state, message, 0, 0, 0.0);
}

void StackManager::setDeployDownloadProgress(const std::string& state,
                                             const std::string& message,
                                             uint64_t bytes,
                                             uint64_t totalBytes,
                                             double speedBps) const {
    std::lock_guard<std::mutex> lock(m_progressMutex);
    m_progress.state = state;
    m_progress.message = message;
    m_progress.progressBytes = totalBytes > 0 ? bytes : 0;
    m_progress.progressTotalBytes = totalBytes;
    m_progress.progressSpeedBps = totalBytes > 0 && speedBps > 0.0 ? speedBps : 0.0;
}

void StackManager::finishDeployProgress(const ApplyResult& result) {
    const int canceledRev = getCanceledRevision();
    std::lock_guard<std::mutex> lock(m_progressMutex);
    if (!m_partialLine.empty()) {
        pushDeployLine(m_partialLine);
        m_partialLine.clear();
    }
    m_progress.canceledRevision = canceledRev;
    m_progress.progressBytes = 0;
    m_progress.progressTotalBytes = 0;
    m_progress.progressSpeedBps = 0.0;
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

    if (files.composeYml.find("HOST_AMD_") != std::string::npos) {
        envFile = withHostAmdGidsEnv(envFile);
    }
    if (files.composeYml.find("HOST_DOCKER_GID") != std::string::npos) {
        envFile = withHostDockerGidEnv(envFile);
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
    const bool hasServices = composeHasServices(files.composeYml);
    bool stoppedPrevious = false;
    // Brings back the previous stack's containers after they were stopped for an empty deploy that
    // then could not be completed. Expects the previous stack to be back in m_stackDir.
    const auto restartStoppedPrevious = [&]() {
        if (!stoppedPrevious) {
            return;
        }
        // Not cancelable: a canceled deploy must still be able to bring the previous stack back.
        const auto rbRes = m_runner.run(
            {"docker", "compose", "-f", (m_stackDir / "compose.yml").string(), "up", "-d", "--build",
             "--remove-orphans"},
            m_stackDir);
        result.output += rbRes.output;
        result.rolledBack = (rbRes.exitCode == 0);
    };
    if (!hasServices && hadPrevious) {
        // No services assigned: stop the previous stack while it still lives in m_stackDir, so docker
        // compose uses the same project name ("stack") it was started with. Doing this after the swap
        // below would run against stack.prev/ and target a different project.
        const auto previousCompose = m_stackDir / "compose.yml";
        std::string previousComposeYml;
        if (std::filesystem::exists(previousCompose, ec)) {
            std::ifstream in(previousCompose, std::ios::binary);
            previousComposeYml.assign(std::istreambuf_iterator<char>(in), std::istreambuf_iterator<char>());
        }
        // An empty previous stack never started containers; docker compose down would fail on it
        // the same way up does ("no service selected").
        if (composeHasServices(previousComposeYml)) {
            setDeployPhase("starting", "No services assigned, stopping previous stack...");
            const auto downRes = runDeployCommand(
                {"docker", "compose", "-f", previousCompose.string(), "down", "--remove-orphans"}, m_stackDir);
            result.output += downRes.output;
            if (downRes.canceled || isCancelRequested()) {
                std::filesystem::remove_all(m_stagingDir, ec);
                result.canceled = true;
                stoppedPrevious = true;  // the teardown may be partial; restart what was running
                restartStoppedPrevious();
                result.rolledBack = false;
                return result;
            }
            if (downRes.exitCode != 0) {
                std::filesystem::remove_all(m_stagingDir, ec);
                stoppedPrevious = true;  // the teardown may be partial; restart what was running
                restartStoppedPrevious();
                result.error = "docker compose down --remove-orphans failed (exit "
                    + std::to_string(downRes.exitCode) + ")";
                const std::string details = tail(downRes.output);
                if (!details.empty()) {
                    result.error += ":\n" + details;
                }
                return result;
            }
            stoppedPrevious = true;
        }
    }

    if (hadPrevious) {
        std::filesystem::remove_all(m_prevStackDir, ec);
        std::filesystem::rename(m_stackDir, m_prevStackDir, ec);
        if (ec) {
            std::filesystem::remove_all(m_stagingDir, ec);
            result.error = "Failed to back up previous stack";
            restartStoppedPrevious();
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
        restartStoppedPrevious();
        return result;
    }

    const std::string composeFile = (m_stackDir / "compose.yml").string();

    if (isCancelRequested()) {
        if (hadPrevious && std::filesystem::exists(m_prevStackDir, ec)) {
            std::filesystem::remove_all(m_stackDir, ec);
            std::filesystem::rename(m_prevStackDir, m_stackDir, ec);
        }
        result.canceled = true;
        if (!ec) {
            restartStoppedPrevious();
        }
        return result;
    }

    if (!hasServices) {
        result.output += stoppedPrevious
            ? "No services assigned; stopped the previous stack.\n"
            : "No services assigned; nothing to start.\n";
        result.ok = true;
        return result;
    }

    // Images are built locally from the Rueckgrat source; nothing is pulled.
    setDeployPhase("building", "Building and starting containers...");
    const auto upRes = runDeployCommand(
        {"docker", "compose", "-f", composeFile, "up", "-d", "--build", "--remove-orphans"}, m_stackDir);
    result.output += upRes.output;

    if (hadPrevious && upRes.exitCode == 0 && !(upRes.canceled || isCancelRequested())) {
        // stack/ was renamed to stack.prev and replaced by a new directory. Containers that bind-mount
        // files from the stack directory (caddy: ./caddy/Caddyfile and ./caddy/certs, hub/node: ./config)
        // and were not recreated by up -d stay attached to the old directory, which the next deploy
        // deletes as stack.prev. Recreate them so they mount the new stack directory.
        const auto recreateRes = recreateStackBindMountServices(files.composeYml, composeFile);
        result.output += recreateRes.output;
        if (recreateRes.canceled || isCancelRequested()) {
            if (std::filesystem::exists(m_prevStackDir, ec)) {
                std::filesystem::remove_all(m_stackDir, ec);
                std::filesystem::rename(m_prevStackDir, m_stackDir, ec);
            }
            result.canceled = true;
            return result;
        }
        if (recreateRes.exitCode != 0) {
            result.error = "docker compose up -d --force-recreate failed (exit "
                + std::to_string(recreateRes.exitCode) + ")";
            const std::string details = tail(recreateRes.output);
            if (!details.empty()) {
                result.error += ":\n" + details;
            }
            if (std::filesystem::exists(m_prevStackDir, ec)) {
                std::filesystem::remove_all(m_stackDir, ec);
                std::filesystem::rename(m_prevStackDir, m_stackDir, ec);
                if (!ec) {
                    setDeployPhase("building", "Recreate failed, rolling back to previous stack...");
                    const auto rbRes = runDeployCommand(
                        {"docker", "compose", "-f", composeFile, "up", "-d", "--build", "--remove-orphans"},
                        m_stackDir);
                    result.output += rbRes.output;
                    std::string previousComposeYml;
                    {
                        std::ifstream in(composeFile, std::ios::binary);
                        previousComposeYml.assign(std::istreambuf_iterator<char>(in), std::istreambuf_iterator<char>());
                    }
                    const auto rbRecreate = recreateStackBindMountServices(previousComposeYml, composeFile);
                    result.output += rbRecreate.output;
                    result.rolledBack = rbRes.exitCode == 0 && rbRecreate.exitCode == 0;
                }
            }
            return result;
        }
    }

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
                // Containers the failed stack started may still mount its deleted directory.
                std::string previousComposeYml;
                {
                    std::ifstream in(composeFile, std::ios::binary);
                    previousComposeYml.assign(std::istreambuf_iterator<char>(in), std::istreambuf_iterator<char>());
                }
                const auto rbRecreate = recreateStackBindMountServices(previousComposeYml, composeFile);
                result.output += rbRecreate.output;
                result.rolledBack = rbRes.exitCode == 0 && rbRecreate.exitCode == 0;
            }
        }
        return result;
    }

    result.ok = true;
    return result;
}

namespace {

std::string trimYaml(std::string value) {
    const auto notSpace = [](unsigned char c) { return !std::isspace(c); };
    value.erase(value.begin(), std::find_if(value.begin(), value.end(), notSpace));
    value.erase(std::find_if(value.rbegin(), value.rend(), notSpace).base(), value.end());
    return value;
}

std::string unquoteYaml(std::string value) {
    value = trimYaml(std::move(value));
    if (value.size() >= 2 && (value.front() == '"' || value.front() == '\'') && value.back() == value.front()) {
        value = value.substr(1, value.size() - 2);
    }
    return value;
}

// Bind mount sources resolved relative to the compose file's directory (the stack directory).
bool isStackRelativeMountSource(const std::string& source) {
    if (source.empty() || source.front() == '/' || source.front() == '~' || source.front() == '$') {
        return false;
    }
    if (source == "." || source == ".." || source.rfind("./", 0) == 0 || source.rfind("../", 0) == 0) {
        return true;
    }
    // "dir/file" is a relative path; a bare name without '/' is a named volume.
    return source.find('/') != std::string::npos;
}

// Source of a short volume entry "source:target[:mode]", empty for an anonymous volume ("/target").
std::string shortVolumeSource(const std::string& entry) {
    if (entry.empty() || entry.front() == '/') {
        return {};
    }
    const size_t colon = entry.find(':');
    return colon == std::string::npos ? std::string{} : entry.substr(0, colon);
}

} // namespace

std::vector<std::string> StackManager::servicesWithStackBindMounts(const std::string& composeYml) {
    std::vector<std::string> services;
    std::istringstream lines(composeYml);
    std::string rawLine;
    bool inServices = false;
    std::string currentService;
    size_t serviceIndent = std::string::npos;
    bool inVolumes = false;
    size_t volumesIndent = 0;
    bool currentAdded = false;
    const auto addCurrent = [&]() {
        if (!currentService.empty() && !currentAdded) {
            services.push_back(currentService);
            currentAdded = true;
        }
    };
    while (std::getline(lines, rawLine)) {
        if (!rawLine.empty() && rawLine.back() == '\r') {
            rawLine.pop_back();
        }
        const std::string content = trimYaml(rawLine);
        if (content.empty() || content.front() == '#') {
            continue;
        }
        const size_t indent = rawLine.find_first_not_of(" \t");
        if (!inServices) {
            if (indent == 0 && (content == "services:" || content.rfind("services:", 0) == 0)) {
                inServices = true;
            }
            continue;
        }
        if (indent == 0) {
            break;  // next top-level key
        }
        if (serviceIndent == std::string::npos || (indent <= serviceIndent && content.front() != '-')) {
            if (content.front() == '-') {
                continue;
            }
            serviceIndent = indent;
            const size_t colon = content.find(':');
            currentService = colon == std::string::npos ? std::string{} : unquoteYaml(content.substr(0, colon));
            inVolumes = false;
            currentAdded = false;
            continue;
        }
        if (currentService.empty()) {
            continue;
        }
        if (inVolumes && indent <= volumesIndent && content.front() != '-') {
            inVolumes = false;
        }
        if (!inVolumes) {
            if (content == "volumes:" || content.rfind("volumes:", 0) == 0) {
                const std::string inlineValue = trimYaml(content.substr(std::string("volumes:").size()));
                if (!inlineValue.empty() && inlineValue.front() == '[') {
                    // volumes: ["./config:/x", "data:/y"]
                    std::string list = inlineValue.substr(1);
                    const size_t close = list.rfind(']');
                    if (close != std::string::npos) {
                        list = list.substr(0, close);
                    }
                    std::istringstream items(list);
                    std::string item;
                    while (std::getline(items, item, ',')) {
                        if (isStackRelativeMountSource(shortVolumeSource(unquoteYaml(item)))) {
                            addCurrent();
                        }
                    }
                } else {
                    inVolumes = true;
                    volumesIndent = indent;
                }
            }
            continue;
        }
        if (content.front() == '-') {
            const std::string item = unquoteYaml(content.substr(1));
            if (item.rfind("source:", 0) == 0) {
                if (isStackRelativeMountSource(unquoteYaml(item.substr(7)))) {
                    addCurrent();
                }
            } else if (isStackRelativeMountSource(shortVolumeSource(item))) {
                addCurrent();
            }
            continue;
        }
        if (content.rfind("source:", 0) == 0) {
            // long syntax: - type: bind / source: ./config / target: /x
            if (isStackRelativeMountSource(unquoteYaml(content.substr(7)))) {
                addCurrent();
            }
        }
    }
    return services;
}

CommandRunner::Result StackManager::recreateStackBindMountServices(const std::string& composeYml,
                                                                  const std::string& composeFile) {
    const auto services = servicesWithStackBindMounts(composeYml);
    if (services.empty()) {
        return {0, {}};
    }
    std::vector<std::string> args = {"docker", "compose", "-f", composeFile, "up", "-d",
                                     "--force-recreate", "--no-deps", "--no-build"};
    args.insert(args.end(), services.begin(), services.end());
    setDeployPhase("starting", "Recreating containers that mount files from the stack directory...");
    return runDeployCommand(args, m_stackDir);
}

bool StackManager::composeHasServices(const std::string& composeYml) {
    const auto trim = [](std::string value) {
        const auto notSpace = [](unsigned char c) { return !std::isspace(c); };
        value.erase(value.begin(), std::find_if(value.begin(), value.end(), notSpace));
        value.erase(std::find_if(value.rbegin(), value.rend(), notSpace).base(), value.end());
        return value;
    };
    // Drops a trailing "# comment" (a # starts a comment only at the start or after whitespace).
    const auto stripComment = [](const std::string& line) {
        for (size_t i = 0; i < line.size(); ++i) {
            if (line[i] == '#' && (i == 0 || std::isspace(static_cast<unsigned char>(line[i - 1])))) {
                return line.substr(0, i);
            }
        }
        return line;
    };
    const auto isEmptyValue = [&](const std::string& value) {
        std::string compact;
        for (const char c : value) {
            if (!std::isspace(static_cast<unsigned char>(c))) {
                compact += c;
            }
        }
        return compact.empty() || compact == "{}" || compact == "null" || compact == "~";
    };

    std::istringstream lines(composeYml);
    std::string rawLine;
    bool inServices = false;
    while (std::getline(lines, rawLine)) {
        const std::string line = stripComment(rawLine);
        const std::string content = trim(line);
        if (content.empty() || content == "---" || content == "...") {
            continue;
        }
        const size_t indent = line.find_first_not_of(" \\t");
        if (!inServices) {
            if (indent != 0) {
                continue;
            }
            std::string key = content;
            std::string value;
            const size_t colon = content.find(':');
            if (colon != std::string::npos) {
                key = trim(content.substr(0, colon));
                value = trim(content.substr(colon + 1));
            }
            if (key.size() >= 2 && (key.front() == '\"' || key.front() == '\'') && key.back() == key.front()) {
                key = key.substr(1, key.size() - 2);
            }
            if (key != "services" || colon == std::string::npos) {
                continue;
            }
            if (!isEmptyValue(value)) {
                return true;  // e.g. services: {node: {...}}
            }
            inServices = true;
            continue;
        }
        if (indent == 0) {
            break;  // next top-level key (volumes:, networks:, ...)
        }
        if (!isEmptyValue(content)) {
            return true;
        }
    }
    return false;
}

bool StackManager::isValidServiceName(const std::string& service) {
    if (service.empty() || service.size() > 128) {
        return false;
    }
    for (const unsigned char c : service) {
        if (!std::isalnum(c) && c != '_' && c != '-' && c != '.') {
            return false;
        }
    }
    return std::isalnum(static_cast<unsigned char>(service.front())) != 0;
}

StackManager::ContainerControlResult StackManager::controlContainer(const std::string& service,
                                                                   const std::string& action) const {
    ContainerControlResult result;
    if (action != "start" && action != "stop") {
        result.error = "Unknown container action: " + action;
        return result;
    }
    if (!isValidServiceName(service)) {
        result.error = "Invalid container service name";
        return result;
    }
    std::error_code ec;
    const auto composePath = m_stackDir / "compose.yml";
    if (!std::filesystem::exists(composePath, ec)) {
        result.error = "No deployed stack";
        return result;
    }
    // Only services of this node's stack, never other containers on the host.
    {
        std::ifstream in(composePath, std::ios::binary);
        const std::string composeYml{std::istreambuf_iterator<char>(in), std::istreambuf_iterator<char>()};
        bool found = false;
        std::istringstream lines(composeYml);
        std::string line;
        while (std::getline(lines, line)) {
            if (!line.empty() && line.back() == '\r') {
                line.pop_back();
            }
            if (line == "  " + service + ":") {
                found = true;
                break;
            }
        }
        if (!found) {
            result.error = "Unknown stack service: " + service;
            return result;
        }
    }
    const auto res = m_runner.run(
        {"docker", "compose", "-f", composePath.string(), action, service}, m_stackDir);
    if (res.exitCode != 0) {
        result.error = "docker compose " + action + " " + service + " failed (exit " + std::to_string(res.exitCode) + ")";
        if (!res.output.empty()) {
            result.error += ": " + res.output.substr(0, 300);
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
    {
        std::ifstream in(composePath, std::ios::binary);
        const std::string composeYml{std::istreambuf_iterator<char>(in), std::istreambuf_iterator<char>()};
        if (!composeHasServices(composeYml)) {
            // Nothing was started for this stack, and docker compose ps fails with "no service selected".
            return statuses;
        }
    }

    const auto res = m_runner.run(
        {"docker", "compose", "-f", composePath.string(), "ps", "-a", "--format", "json"},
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
    if (files.sourceUrl.rfind("/api/cluster/local-source/", 0) == 0 && m_state != nullptr) {
        std::string hubBase = m_state->getHubUrl();
        while (!hubBase.empty() && hubBase.back() == '/') {
            hubBase.pop_back();
        }
        if (isHttpUrl(hubBase)) {
            StackFiles resolved = files;
            resolved.sourceUrl = hubBase + files.sourceUrl;
            return downloadAndExtractSource(resolved);
        }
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

namespace {

struct ParsedHttpUrl {
    bool valid = false;
    bool isHttps = false;
    std::string host;
    uint16_t port = 0;
    std::string path;
};

ParsedHttpUrl parseHttpUrl(const std::string& url) {
    ParsedHttpUrl out;
    const auto schemePos = url.find("://");
    if (schemePos == std::string::npos) {
        return out;
    }
    const std::string scheme = url.substr(0, schemePos);
    if (scheme == "https") {
        out.isHttps = true;
        out.port = 443;
    } else if (scheme == "http") {
        out.isHttps = false;
        out.port = 80;
    } else {
        return out;
    }
    const size_t hostStart = schemePos + 3;
    const size_t pathPos = url.find('/', hostStart);
    const std::string authority = (pathPos == std::string::npos)
        ? url.substr(hostStart)
        : url.substr(hostStart, pathPos - hostStart);
    out.path = (pathPos == std::string::npos) ? "/" : url.substr(pathPos);
    if (authority.empty()) {
        return out;
    }
    if (authority.front() == '[') {
        const auto closeBracket = authority.find(']');
        if (closeBracket == std::string::npos) {
            return out;
        }
        out.host = authority.substr(1, closeBracket - 1);
        if (closeBracket + 1 < authority.size() && authority[closeBracket + 1] == ':') {
            try {
                const int p = std::stoi(authority.substr(closeBracket + 2));
                if (p <= 0 || p > 65535) return out;
                out.port = static_cast<uint16_t>(p);
            } catch (const std::exception&) {
                return out;
            }
        }
    } else {
        const auto colonPos = authority.rfind(':');
        if (colonPos != std::string::npos) {
            out.host = authority.substr(0, colonPos);
            try {
                const int p = std::stoi(authority.substr(colonPos + 1));
                if (p <= 0 || p > 65535) return out;
                out.port = static_cast<uint16_t>(p);
            } catch (const std::exception&) {
                return out;
            }
        } else {
            out.host = authority;
        }
    }
    out.valid = !out.host.empty();
    return out;
}

std::string toLowerAscii(std::string s) {
    std::transform(s.begin(), s.end(), s.begin(), [](unsigned char c) {
        return static_cast<char>(std::tolower(c));
    });
    return s;
}

bool decodeChunkedBody(const std::string& raw, std::string& outDecoded) {
    outDecoded.clear();
    size_t pos = 0;
    while (pos < raw.size()) {
        const auto lineEnd = raw.find("\r\n", pos);
        if (lineEnd == std::string::npos) {
            return false;
        }
        std::string sizeStr = raw.substr(pos, lineEnd - pos);
        const auto semi = sizeStr.find(';');
        if (semi != std::string::npos) {
            sizeStr = sizeStr.substr(0, semi);
        }
        size_t chunkSize = 0;
        try {
            chunkSize = std::stoull(sizeStr, nullptr, 16);
        } catch (const std::exception&) {
            return false;
        }
        pos = lineEnd + 2;
        if (chunkSize == 0) {
            return true;
        }
        if (pos + chunkSize > raw.size()) {
            return false;
        }
        outDecoded.append(raw, pos, chunkSize);
        pos += chunkSize;
        if (pos + 2 <= raw.size() && raw[pos] == '\r' && raw[pos + 1] == '\n') {
            pos += 2;
        }
    }
    return false;
}

struct PinnedDownloadResult {
    bool ok = false;
    bool canceled = false;
    int status = 0;
    std::string location;
    std::string body;
    std::string error;
};

PinnedDownloadResult downloadPinnedHttps(
    const ParsedHttpUrl& url,
    const std::string& expectedFingerprint,
    const std::function<bool()>& isCanceled,
    const std::function<void(uint64_t)>& onProgress) {
    PinnedDownloadResult out;

    addrinfo hints{};
    hints.ai_family = AF_UNSPEC;
    hints.ai_socktype = SOCK_STREAM;

    addrinfo* addrs = nullptr;
    const std::string portStr = std::to_string(url.port);
    if (::getaddrinfo(url.host.c_str(), portStr.c_str(), &hints, &addrs) != 0 || addrs == nullptr) {
        out.error = "Failed to resolve Hub host: " + url.host;
        return out;
    }

    int sock = -1;
    for (addrinfo* rp = addrs; rp != nullptr; rp = rp->ai_next) {
        sock = ::socket(rp->ai_family, rp->ai_socktype, rp->ai_protocol);
        if (sock < 0) {
            continue;
        }
        timeval tv{};
        tv.tv_sec = 15;
        ::setsockopt(sock, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
        ::setsockopt(sock, SOL_SOCKET, SO_SNDTIMEO, &tv, sizeof(tv));
        if (::connect(sock, rp->ai_addr, rp->ai_addrlen) == 0) {
            break;
        }
        ::close(sock);
        sock = -1;
    }
    ::freeaddrinfo(addrs);

    if (sock < 0) {
        out.error = "Failed to connect to Hub at " + url.host + ":" + portStr;
        return out;
    }

    // Use a 2-second read timeout so cancellation is responsive during long downloads.
    timeval rtv{};
    rtv.tv_sec = 2;
    ::setsockopt(sock, SOL_SOCKET, SO_RCVTIMEO, &rtv, sizeof(rtv));

    using SslCtxPtr = std::unique_ptr<SSL_CTX, decltype(&SSL_CTX_free)>;
    using SslPtr = std::unique_ptr<SSL, decltype(&SSL_free)>;
    using X509Ptr = std::unique_ptr<X509, decltype(&X509_free)>;

    SslCtxPtr ctx(SSL_CTX_new(TLS_client_method()), &SSL_CTX_free);
    if (!ctx) {
        ::close(sock);
        out.error = "Failed to create TLS context";
        return out;
    }
    SslPtr ssl(SSL_new(ctx.get()), &SSL_free);
    if (!ssl) {
        ::close(sock);
        out.error = "Failed to create SSL handle";
        return out;
    }
    SSL_set_tlsext_host_name(ssl.get(), url.host.c_str());
    SSL_set_fd(ssl.get(), sock);

    if (SSL_connect(ssl.get()) != 1) {
        ::close(sock);
        out.error = "TLS handshake with Hub failed";
        return out;
    }

    X509Ptr peerCert(SSL_get1_peer_certificate(ssl.get()), &X509_free);
    if (!peerCert) {
        SSL_shutdown(ssl.get());
        ::close(sock);
        out.error = "Hub presented no TLS certificate";
        return out;
    }
    const std::string actualFp = NodeIdentity::computeCertFingerprint(peerCert.get());
    if (actualFp != expectedFingerprint) {
        SSL_shutdown(ssl.get());
        ::close(sock);
        out.error = "Hub TLS certificate fingerprint mismatch";
        return out;
    }

    std::ostringstream req;
    req << "GET " << url.path << " HTTP/1.1\r\n"
        << "Host: " << url.host << ":" << url.port << "\r\n"
        << "Accept: application/gzip, */*\r\n"
        << "Connection: close\r\n\r\n";
    const std::string rawReq = req.str();
    size_t totalSent = 0;
    while (totalSent < rawReq.size()) {
        if (isCanceled()) {
            SSL_shutdown(ssl.get());
            ::close(sock);
            out.canceled = true;
            return out;
        }
        const int written = SSL_write(
            ssl.get(),
            rawReq.data() + totalSent,
            static_cast<int>(rawReq.size() - totalSent));
        if (written <= 0) {
            SSL_shutdown(ssl.get());
            ::close(sock);
            out.error = "Failed to write source download request to Hub";
            return out;
        }
        totalSent += static_cast<size_t>(written);
    }

    std::string rawResp;
    std::array<char, 16384> buf{};
    auto deadline = std::chrono::steady_clock::now() + std::chrono::seconds(300);
    auto lastProgress = std::chrono::steady_clock::now();
    for (;;) {
        if (isCanceled()) {
            SSL_shutdown(ssl.get());
            ::close(sock);
            out.canceled = true;
            return out;
        }
        const int n = SSL_read(ssl.get(), buf.data(), static_cast<int>(buf.size()));
        if (n > 0) {
            rawResp.append(buf.data(), static_cast<size_t>(n));
            const auto now = std::chrono::steady_clock::now();
            if (now - lastProgress >= std::chrono::milliseconds(500)) {
                lastProgress = now;
                onProgress(rawResp.size());
            }
            continue;
        }
        const int sslErr = SSL_get_error(ssl.get(), n);
        if (sslErr == SSL_ERROR_ZERO_RETURN || (n == 0 && sslErr == SSL_ERROR_SYSCALL && errno == 0)) {
            break;
        }
        if (sslErr == SSL_ERROR_SYSCALL && (errno == EAGAIN || errno == EWOULDBLOCK || errno == EINTR)) {
            if (std::chrono::steady_clock::now() >= deadline) {
                SSL_shutdown(ssl.get());
                ::close(sock);
                out.error = "Timed out downloading source archive from Hub";
                return out;
            }
            continue;
        }
        break;
    }

    SSL_shutdown(ssl.get());
    ::close(sock);

    const auto headerEnd = rawResp.find("\r\n\r\n");
    if (headerEnd == std::string::npos) {
        out.error = "Malformed HTTP response from Hub";
        return out;
    }

    const std::string headerBlock = rawResp.substr(0, headerEnd);
    const auto firstLineEnd = headerBlock.find("\r\n");
    const std::string statusLine = headerBlock.substr(0, firstLineEnd);
    std::istringstream statusStream(statusLine);
    std::string httpVer;
    statusStream >> httpVer >> out.status;

    bool isChunked = false;
    std::istringstream hdrStream(headerBlock);
    std::string line;
    std::getline(hdrStream, line); // skip status line
    while (std::getline(hdrStream, line)) {
        if (!line.empty() && line.back() == '\r') {
            line.pop_back();
        }
        const auto colon = line.find(':');
        if (colon == std::string::npos) continue;
        const std::string key = toLowerAscii(line.substr(0, colon));
        std::string val = line.substr(colon + 1);
        const auto firstNotSpace = val.find_first_not_of(" \t");
        val = (firstNotSpace == std::string::npos) ? "" : val.substr(firstNotSpace);
        if (key == "location") {
            out.location = val;
        } else if (key == "transfer-encoding" && toLowerAscii(val).find("chunked") != std::string::npos) {
            isChunked = true;
        }
    }

    std::string rawBody = rawResp.substr(headerEnd + 4);
    if (isChunked) {
        if (!decodeChunkedBody(rawBody, out.body)) {
            out.error = "Malformed chunked HTTP response from Hub";
            return out;
        }
    } else {
        out.body = std::move(rawBody);
    }

    out.ok = true;
    return out;
}

} // namespace

StackManager::SourceResult StackManager::downloadAndExtractSource(const StackFiles& files) const {
    SourceResult result;

    // Follow redirects manually because cpp-httplib's built-in redirect handler
    // decodes percent-encoded characters (turning %23 into '#' and triggering HTTP 400).
    std::string currentUrl = files.sourceUrl;
    const ParsedHttpUrl pinnedHubUrl = (m_state != nullptr)
        ? parseHttpUrl(m_state->getHubUrl())
        : ParsedHttpUrl{};
    const std::string pinnedHubFp = (m_state != nullptr)
        ? toLowerAscii(m_state->getHubCertFingerprint())
        : std::string{};

    int finalStatus = 0;
    std::string downloadedBody;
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

        const ParsedHttpUrl parsedCurrent = parseHttpUrl(currentUrl);
        const bool usePinnedHubTls = parsedCurrent.valid
            && parsedCurrent.isHttps
            && pinnedHubUrl.valid
            && pinnedHubUrl.isHttps
            && pinnedHubFp.size() == 64
            && toLowerAscii(parsedCurrent.host) == toLowerAscii(pinnedHubUrl.host)
            && parsedCurrent.port == pinnedHubUrl.port;

        int status = 0;
        std::string location;
        if (usePinnedHubTls) {
            const auto pinned = downloadPinnedHttps(
                parsedCurrent,
                pinnedHubFp,
                [this]() { return isCancelRequested(); },
                [this](uint64_t receivedBytes) {
                    std::ostringstream msg;
                    msg << "Downloading source tarball... " << std::fixed << std::setprecision(1)
                        << (static_cast<double>(receivedBytes) / (1024.0 * 1024.0)) << " MB";
                    setDeployPhase("downloading", msg.str());
                });
            if (pinned.canceled || isCancelRequested()) {
                result.canceled = true;
                return result;
            }
            if (!pinned.ok) {
                result.error = "Failed to download source archive " + files.sourceUrl + ": " + pinned.error;
                return result;
            }
            status = pinned.status;
            location = pinned.location;
            downloadedBody = std::move(pinned.body);
        } else {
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
            const auto response = client.Get(path, [&](const char* data, size_t length) {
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
            if (isCancelRequested()) {
                result.canceled = true;
                return result;
            }
            if (!response) {
                result.error = "Failed to download source archive " + files.sourceUrl + ": "
                    + httplib::to_string(response.error());
                return result;
            }
            status = response->status;
            location = response->get_header_value("Location");
            downloadedBody = std::move(body);
        }

        finalStatus = status;
        const bool isRedirect = (status == 301 || status == 302 || status == 303
                                 || status == 307 || status == 308);
        if (!isRedirect) {
            break;
        }
        if (hop == kMaxRedirects) {
            result.error = "Failed to download source archive " + files.sourceUrl + ": too many redirects";
            return result;
        }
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

    if (finalStatus != 200) {
        result.error = "Failed to download source archive " + files.sourceUrl + ": HTTP "
            + std::to_string(finalStatus);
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
        out.write(downloadedBody.data(), static_cast<std::streamsize>(downloadedBody.size()));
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

static std::string randomHexSecret(size_t numBytes = 32) {
    std::vector<unsigned char> buf(numBytes);
    if (RAND_bytes(buf.data(), static_cast<int>(buf.size())) != 1) {
        std::ifstream urandom("/dev/urandom", std::ios::binary);
        urandom.read(reinterpret_cast<char*>(buf.data()), static_cast<std::streamsize>(buf.size()));
    }
    std::ostringstream oss;
    oss << std::hex << std::setfill('0');
    for (unsigned char b : buf) {
        oss << std::setw(2) << static_cast<unsigned int>(b);
    }
    return oss.str();
}

static std::string quoteEnvValue(const std::string& value) {
    std::string quoted = "\"";
    for (const char c : value) {
        if (c == '\n' || c == '\r') {
            continue;
        }
        if (c == '"' || c == '\\' || c == '$' || c == '`') {
            quoted.push_back('\\');
        }
        quoted.push_back(c);
    }
    quoted.push_back('"');
    return quoted;
}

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
        "HUB_SECRET_KEY=" + randomHexSecret(32) + "\n"
        "NODE_AUTH_TOKEN=" + randomHexSecret(32) + "\n"
        "CADDY_HTTP_PORT=80\n"
        "CADDY_HTTPS_PORT=443\n"
        "SIGNUP_MODE=invite\n";
    // The Hub initializes default_source_url / local_source_dir from these on its first start, so the
    // cluster install builds from the same source the bootstrap used instead of falling back to master.
    const std::string bootstrapSource = sourceUrl.empty() ? std::string(kDefaultSourceUrl) : sourceUrl;
    if (isHttpUrl(bootstrapSource)) {
        files.envFile += "RUECKGRAT_DEFAULT_SOURCE_URL=" + quoteEnvValue(bootstrapSource) + "\n";
    } else {
        files.envFile += "RUECKGRAT_LOCAL_SOURCE_DIR=" + quoteEnvValue(bootstrapSource) + "\n";
    }

    // Built locally from the Rueckgrat source (${RUECKGRAT_SRC_DIR}), mirroring hub & caddy in
    // the hub's stack. /hub/config comes from ./config next to this compose file.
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
        // #325 the hub machine's CUPS socket folder, for the print tool
        "      - /run/cups:/run/cups\n"
        "      - /var/run/docker.sock:/var/run/docker.sock\n"
        "    group_add:\n"
        "      - \"${HOST_DOCKER_GID:-989}\"\n"
        "    environment:\n"
        "      SIGNUP_MODE: ${SIGNUP_MODE:-invite}\n"
        "      HUB_PORT: ${HUB_PORT:-14223}\n"
        "      HUB_SECRET_KEY: ${HUB_SECRET_KEY:-}\n"
        "      NODE_AUTH_TOKEN: ${NODE_AUTH_TOKEN:-}\n"
        "      RUECKGRAT_CLUSTER_NAME: ${RUECKGRAT_CLUSTER_NAME}\n"
        "      RUECKGRAT_CLUSTER_ID: ${RUECKGRAT_CLUSTER_ID:-}\n"
        "      RUECKGRAT_HUB_NODE_ID: ${RUECKGRAT_HUB_NODE_ID:-}\n"
        "      RUECKGRAT_HUB_AGENT_TOKEN: ${RUECKGRAT_HUB_AGENT_TOKEN:-}\n"
        "      RUECKGRAT_HUB_HOSTNAME: ${RUECKGRAT_HUB_HOSTNAME:-}\n"
        "      RUECKGRAT_HUB_URL: ${RUECKGRAT_HUB_URL:-}\n"
        "      RUECKGRAT_DEFAULT_SOURCE_URL: ${RUECKGRAT_DEFAULT_SOURCE_URL:-}\n"
        "      RUECKGRAT_LOCAL_SOURCE_DIR: ${RUECKGRAT_LOCAL_SOURCE_DIR:-}\n"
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
        "    default_sni rueckgrat.hub\n"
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

namespace {

std::optional<uint32_t> lookupGroupGid(const char* groupName) {
    long bufSize = ::sysconf(_SC_GETGR_R_SIZE_MAX);
    if (bufSize <= 0 || bufSize > 65536) {
        bufSize = 16384;
    }
    std::vector<char> buffer(static_cast<size_t>(bufSize));
    struct group grp{};
    struct group* result = nullptr;
    if (::getgrnam_r(groupName, &grp, buffer.data(), buffer.size(), &result) == 0 && result != nullptr) {
        return static_cast<uint32_t>(result->gr_gid);
    }
    return std::nullopt;
}

std::optional<uint32_t> lookupDeviceGid(const char* path) {
    struct stat st{};
    if (::stat(path, &st) == 0 && st.st_gid != 0) {
        return static_cast<uint32_t>(st.st_gid);
    }
    return std::nullopt;
}

bool envHasKey(const std::string& envFile, const std::string& key) {
    const std::string prefix = key + "=";
    std::istringstream lines(envFile);
    std::string line;
    while (std::getline(lines, line)) {
        const auto first = line.find_first_not_of(" \t");
        if (first != std::string::npos && line.compare(first, prefix.size(), prefix) == 0) {
            return true;
        }
    }
    return false;
}

} // namespace

std::string StackManager::withHostAmdGidsEnv(const std::string& envFile,
                                             const std::optional<uint32_t>& videoGid,
                                             const std::optional<uint32_t>& renderGid) {
    std::string result = envFile;
    if (!result.empty() && result.back() != '\n') {
        result.push_back('\n');
    }
    if (videoGid.has_value() && !envHasKey(result, "HOST_AMD_VIDEO")) {
        result += "HOST_AMD_VIDEO=" + std::to_string(*videoGid) + "\n";
    }
    if (renderGid.has_value() && !envHasKey(result, "HOST_AMD_RENDER")) {
        result += "HOST_AMD_RENDER=" + std::to_string(*renderGid) + "\n";
    }
    return result;
}

std::string StackManager::withHostAmdGidsEnv(const std::string& envFile) {
    const auto videoGid = lookupGroupGid("video");
    auto renderGid = lookupDeviceGid("/dev/kfd");
    if (!renderGid.has_value()) {
        renderGid = lookupGroupGid("render");
    }
    return withHostAmdGidsEnv(envFile, videoGid, renderGid);
}

std::string StackManager::withHostDockerGidEnv(const std::string& envFile,
                                               const std::optional<uint32_t>& dockerGid) {
    std::string result = envFile;
    if (!result.empty() && result.back() != '\n') {
        result.push_back('\n');
    }
    if (dockerGid.has_value() && !envHasKey(result, "HOST_DOCKER_GID")) {
        result += "HOST_DOCKER_GID=" + std::to_string(*dockerGid) + "\n";
    }
    return result;
}

std::string StackManager::withHostDockerGidEnv(const std::string& envFile) {
    auto dockerGid = lookupDeviceGid("/var/run/docker.sock");
    if (!dockerGid.has_value()) {
        dockerGid = lookupGroupGid("docker");
    }
    return withHostDockerGidEnv(envFile, dockerGid);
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

namespace {

std::string trimAscii(const std::string& value) {
    size_t begin = 0;
    size_t end = value.size();
    while (begin < end && std::isspace(static_cast<unsigned char>(value[begin]))) {
        ++begin;
    }
    while (end > begin && std::isspace(static_cast<unsigned char>(value[end - 1]))) {
        --end;
    }
    return value.substr(begin, end - begin);
}

std::optional<uint64_t> parseUintHeader(const std::string& value) {
    const std::string digits = trimAscii(value);
    if (digits.empty() || digits.size() > 19
        || !std::all_of(digits.begin(), digits.end(), [](unsigned char c) { return std::isdigit(c) != 0; })) {
        return std::nullopt;
    }
    try {
        return static_cast<uint64_t>(std::stoull(digits));
    } catch (const std::exception&) {
        return std::nullopt;
    }
}

std::string formatEta(double seconds) {
    if (!std::isfinite(seconds) || seconds < 0.0) {
        return {};
    }
    const auto total = static_cast<uint64_t>(std::llround(seconds));
    if (total < 60) {
        return "~" + std::to_string(std::max<uint64_t>(total, 1)) + "s left";
    }
    if (total < 3600) {
        return "~" + std::to_string((total + 30) / 60) + "m left";
    }
    uint64_t hours = total / 3600;
    uint64_t minutes = ((total % 3600) + 30) / 60;
    if (minutes == 60) {
        ++hours;
        minutes = 0;
    }
    return "~" + std::to_string(hours) + "h " + std::to_string(minutes) + "m left";
}

} // namespace

uint64_t StackManager::parseDownloadTotalBytes(const std::string& dumpedHeaders) {
    int status = 0;
    uint64_t contentLength = 0;
    uint64_t rangeTotal = 0;
    uint64_t result = 0;
    bool haveBlock = false;

    auto finishBlock = [&]() {
        if (!haveBlock) {
            return;
        }
        if (status == 206 && rangeTotal > 0) {
            result = rangeTotal;
        } else if (status == 200 && contentLength > 0) {
            result = contentLength;
        } else if (status >= 400) {
            result = 0;
        }
        // 3xx redirects (often with a tiny Content-Length) leave the previous result unchanged.
    };

    std::istringstream lines(dumpedHeaders);
    std::string line;
    while (std::getline(lines, line)) {
        if (!line.empty() && line.back() == '\r') {
            line.pop_back();
        }
        if (line.rfind("HTTP/", 0) == 0) {
            finishBlock();
            haveBlock = true;
            status = 0;
            contentLength = 0;
            rangeTotal = 0;
            std::istringstream statusLine(line);
            std::string version;
            statusLine >> version >> status;
            continue;
        }
        if (!haveBlock) {
            continue;
        }
        const auto colon = line.find(':');
        if (colon == std::string::npos) {
            continue;
        }
        std::string name = trimAscii(line.substr(0, colon));
        std::transform(name.begin(), name.end(), name.begin(),
                       [](unsigned char c) { return static_cast<char>(std::tolower(c)); });
        const std::string value = trimAscii(line.substr(colon + 1));
        if (name == "content-length") {
            contentLength = parseUintHeader(value).value_or(0);
        } else if (name == "content-range") {
            const auto slash = value.rfind('/');
            if (slash != std::string::npos) {
                rangeTotal = parseUintHeader(value.substr(slash + 1)).value_or(0);
            }
        }
    }
    finishBlock();
    return result;
}

std::string StackManager::formatDownloadProgress(uintmax_t bytes, uint64_t totalBytes, double speedBps) {
    if (totalBytes == 0) {
        return formatByteSize(bytes);
    }
    const uint64_t done = std::min<uint64_t>(bytes, totalBytes);
    const int pct = static_cast<int>(std::llround(100.0 * static_cast<double>(done) / static_cast<double>(totalBytes)));
    // Show both sizes in the unit of the total, e.g. "9.0 / 24.5 GB".
    std::string totalText = formatByteSize(totalBytes);
    const auto space = totalText.rfind(' ');
    const std::string unit = space == std::string::npos ? std::string() : totalText.substr(space + 1);
    double divisor = 1.0;
    if (unit == "KB") divisor = 1024.0;
    else if (unit == "MB") divisor = 1024.0 * 1024.0;
    else if (unit == "GB") divisor = 1024.0 * 1024.0 * 1024.0;
    std::ostringstream oss;
    oss << std::fixed << std::setprecision(1);
    if (divisor == 1.0) {
        oss << done << " / " << totalText;
    } else {
        oss << (static_cast<double>(done) / divisor) << " / " << totalText;
    }
    oss << " (" << std::min(pct, 100) << "%)";
    if (speedBps > 0.0 && std::isfinite(speedBps)) {
        oss << " \xC2\xB7 " << formatByteSize(static_cast<uintmax_t>(speedBps)) << "/s";
        if (done < totalBytes) {
            const std::string eta = formatEta(static_cast<double>(totalBytes - done) / speedBps);
            if (!eta.empty()) {
                oss << " \xC2\xB7 " << eta;
            }
        }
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

    // Size of each model file when known: from disk for files already present, otherwise from a HEAD
    // request. When every size is known, progress covers all files together; otherwise it covers
    // the current file (its size comes from the response headers of the download itself).
    std::vector<uint64_t> fileSizes(total, 0);
    std::vector<bool> filePresent(total, false);
    bool allSizesKnown = true;
    // In the agent data dir: the target's parent directory may not exist yet.
    const std::filesystem::path headPath = m_dataDir / (".model-head-" + std::to_string(::getpid()) + ".headers");
    std::filesystem::create_directories(m_dataDir, ec);
    struct ScopedHeadFile {
        std::filesystem::path path;
        ~ScopedHeadFile() {
            std::error_code rmEc;
            std::filesystem::remove(path, rmEc);
        }
    } headGuard{headPath};
    for (size_t idx = 0; idx < total; ++idx) {
        if (isCancelRequested()) {
            result.canceled = true;
            return result;
        }
        const auto& item = files.modelDownloads[idx];
        const auto& target = targets[idx];
        std::error_code statEc;
        if (std::filesystem::exists(target, statEc) && !statEc
            && std::filesystem::is_regular_file(target, statEc) && !statEc) {
            const auto existingSize = std::filesystem::file_size(target, statEc);
            if (!statEc && existingSize > 0) {
                filePresent[idx] = true;
                fileSizes[idx] = existingSize;
                continue;
            }
        }
        {
            std::error_code rmEc;
            std::filesystem::remove(headPath, rmEc);
        }
        // -I: HEAD request; -o writes the response headers (all redirect hops) to the file.
        std::vector<std::string> headArgs = {
            "curl", "-sSLI",
            "--connect-timeout", "15",
            "--max-time", "30",
            "-o", headPath.string()
        };
        if (item.useHfAuth && !hfConfigGuard.path.empty()) {
            headArgs.push_back("-K");
            headArgs.push_back(hfConfigGuard.path.string());
        }
        headArgs.push_back(item.url);
        const auto headRes = runDeployCommand(headArgs);
        if (headRes.canceled || isCancelRequested()) {
            std::error_code rmEc;
            std::filesystem::remove(headPath, rmEc);
            result.canceled = true;
            return result;
        }
        if (headRes.exitCode == 0) {
            std::ifstream in(headPath, std::ios::binary);
            const std::string headers{std::istreambuf_iterator<char>(in), std::istreambuf_iterator<char>()};
            fileSizes[idx] = parseDownloadTotalBytes(headers);
        }
        std::error_code rmEc;
        std::filesystem::remove(headPath, rmEc);
        if (fileSizes[idx] == 0) {
            allSizesKnown = false;
        }
    }
    uint64_t allTotalBytes = 0;
    for (const uint64_t size : fileSizes) {
        allTotalBytes += size;
    }
    if (allTotalBytes == 0) {
        allSizesKnown = false;
    }

    for (size_t idx = 0; idx < total; ++idx) {
        if (isCancelRequested()) {
            result.canceled = true;
            return result;
        }
        const auto& item = files.modelDownloads[idx];
        const auto& target = targets[idx];
        // Name the file being downloaded, so consecutive shards of one model are distinguishable.
        // The file name alone is enough when it already contains the model id.
        const std::string fileName = target.filename().string();
        std::string label = fileName;
        if (fileName.empty()) {
            label = item.modelId;
        } else if (!item.modelId.empty() && fileName.find(item.modelId) == std::string::npos) {
            label = item.modelId + " " + fileName;
        }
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

        // curl -D dumps the response headers (all redirect hops) so the total size can be read.
        const std::filesystem::path headerPath(partPath.string() + ".headers");
        {
            std::error_code rmEc;
            std::filesystem::remove(headerPath, rmEc);
        }
        curlArgs.insert(curlArgs.end() - 1, {"-D", headerPath.string()});
        struct ScopedHeaderFile {
            std::filesystem::path path;
            ~ScopedHeaderFile() {
                std::error_code rmEc;
                std::filesystem::remove(path, rmEc);
            }
        } headerGuard{headerPath};

        // Bytes of the other files for progress across all files. Files before this one are done
        // (downloaded or already present), and so are later ones that were already present.
        // Later files still to download count toward the total, but not toward the bytes done.
        uint64_t doneOtherBytes = 0;
        uint64_t allOtherBytes = 0;
        for (size_t j = 0; j < total; ++j) {
            if (j == idx) {
                continue;
            }
            allOtherBytes += fileSizes[j];
            if (j < idx || filePresent[j]) {
                doneOtherBytes += fileSizes[j];
            }
        }
        const bool overallProgress = allSizesKnown;

        // Poll .part file size every 500ms so DeployProgress shows live download progress.
        std::mutex pollMutex;
        std::condition_variable pollCv;
        bool curlDone = false;
        std::thread progressThread([&]() {
            std::unique_lock<std::mutex> lock(pollMutex);
            uint64_t lastBytes = 0;
            auto lastTime = std::chrono::steady_clock::now();
            double speedBps = 0.0;
            bool haveSample = false;
            while (!pollCv.wait_for(lock, std::chrono::milliseconds(500), [&]() { return curlDone; })) {
                std::error_code sizeEc;
                const auto bytes = std::filesystem::file_size(partPath, sizeEc);
                if (sizeEc) {
                    continue;
                }
                const auto now = std::chrono::steady_clock::now();
                if (!haveSample) {
                    lastBytes = bytes;
                    lastTime = now;
                    haveSample = true;
                } else {
                    const double elapsed = std::chrono::duration<double>(now - lastTime).count();
                    if (elapsed >= 2.0) {
                        if (bytes >= lastBytes) {
                            const double instant = static_cast<double>(bytes - lastBytes) / elapsed;
                            speedBps = speedBps > 0.0 ? 0.7 * speedBps + 0.3 * instant : instant;
                        } else {
                            speedBps = 0.0;  // restarted from scratch (e.g. curl retry)
                        }
                        lastBytes = bytes;
                        lastTime = now;
                    }
                }
                if (bytes == 0) {
                    continue;
                }

                uint64_t currentTotal = fileSizes[idx];
                {
                    std::ifstream in(headerPath, std::ios::binary);
                    if (in) {
                        const std::string headers{std::istreambuf_iterator<char>(in), std::istreambuf_iterator<char>()};
                        const uint64_t headerTotal = parseDownloadTotalBytes(headers);
                        if (headerTotal > 0) {
                            currentTotal = headerTotal;
                        }
                    }
                }

                uint64_t doneBytes = bytes;
                uint64_t totalBytes = currentTotal;
                if (overallProgress) {
                    const uint64_t currentSize = currentTotal > 0 ? currentTotal : fileSizes[idx];
                    doneBytes = doneOtherBytes + std::min<uint64_t>(bytes, currentSize);
                    totalBytes = allOtherBytes + currentSize;
                } else if (currentTotal > 0 && bytes > currentTotal) {
                    doneBytes = currentTotal;
                }
                setDeployDownloadProgress("downloading_models",
                                          "Downloading " + label + " " + counter + ": "
                                              + formatDownloadProgress(doneBytes, totalBytes, speedBps),
                                          doneBytes, totalBytes, speedBps);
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
        if (!overallProgress) {
            setDeployPhase("downloading_models", "Downloading " + label + " " + counter + ": "
                                                 + formatByteSize(finalSize));
        }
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
