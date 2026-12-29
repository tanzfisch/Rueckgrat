#pragma once

#include <condition_variable>
#include <cstdint>
#include <functional>
#include <filesystem>
#include <mutex>
#include <optional>
#include <thread>
#include <map>
#include <string>
#include <vector>

#include <nlohmann/json.hpp>

#include "agent_state.h"
#include "command_runner.h"

namespace rueckgrat::agent {

class StackManager {
public:
    static constexpr const char* kDefaultSourceUrl =
        "https://github.com/tanzfisch/Rueckgrat/archive/refs/heads/master.tar.gz";

    struct ModelDownload {
        std::string modelId;
        std::string url;
        std::string relPath;
        bool useHfAuth = false;
    };

    struct StackFiles {
        std::string revision;
        std::string composeYml;
        std::string envFile;
        std::map<std::string, std::string> extraFiles;
        // Rueckgrat source to build from: an http(s) .tar.gz URL, or a local directory path
        // (e.g. /home/martin/dev/Rueckgrat). Empty means the stack needs no source.
        std::string sourceUrl;
        // Optional SHA-256 (hex) of a downloaded source archive.
        std::string sourceSha256;
        // Target directory on disk for model files (same path as HOST_MODELS_DIR).
        std::string modelsDir;
        // Registry model files to download before starting containers.
        std::vector<ModelDownload> modelDownloads;
        // Optional Hugging Face access token for gated model downloads (never logged).
        std::string hfToken;
    };

    struct ApplyResult {
        bool ok = false;
        std::string output;
        std::string error;
        bool rolledBack = false;
        bool canceled = false;
    };

    struct ContainerStatus {
        std::string name;
        std::string service;
        std::string state;
        std::string health;

        nlohmann::json toJson() const;
    };

    // Snapshot of the current (or last) deployment, reported to the Hub in every heartbeat.
    struct DeployProgress {
        std::string state = "idle";  // idle|queued|downloading|downloading_models|extracting|building|starting|done|failed|canceled
        std::string targetRevision;
        std::string message;
        int64_t startedAt = 0;  // unix epoch seconds, 0 when idle
        std::vector<std::string> logTail;
        std::string error;
        int canceledRevision = 0;
        // Determinate progress of the current model download; progressTotalBytes == 0 means unknown
        // (indeterminate), e.g. while building images or when the server sent no size.
        uint64_t progressBytes = 0;
        uint64_t progressTotalBytes = 0;
        double progressSpeedBps = 0.0;

        nlohmann::json toJson() const;
        // 0..100 when progressTotalBytes > 0, otherwise -1.
        double getProgressPct() const;
    };

    StackManager(std::filesystem::path dataDir,
                 const CommandRunner& runner,
                 const AgentState* state = nullptr);
    ~StackManager();
    StackManager(const StackManager&) = delete;
    StackManager& operator=(const StackManager&) = delete;

    ApplyResult apply(const StackFiles& files);

    // Queues files for apply() on the background deploy worker and returns immediately.
    // Applies never overlap: while one runs, only the newest queued revision is kept and applied next.
    void requestApply(const StackFiles& files);
    struct ContainerControlResult {
        bool ok = false;
        std::string error;
    };
    // Starts or stops one container of the deployed stack (docker compose start|stop <service>),
    // requested from Hub Management through the heartbeat response.
    ContainerControlResult controlContainer(const std::string& service, const std::string& action) const;
    static bool isValidServiceName(const std::string& service);

    // Cancels an active or queued deploy. When revision == 0, cancels whatever is active/queued.
    // When revision > 0, cancels any active/queued deploy with numeric revision <= revision and
    // ignores future requestApply() calls for revisions <= revision.
    bool cancel(int revision = 0);
    int getCanceledRevision() const;
    static int parseRevisionNumber(const std::string& revision);
    // Called from the deploy worker thread after a queued apply succeeds.
    void setAppliedRevisionCallback(std::function<void(const std::string& revision)> callback);
    DeployProgress getDeployProgress() const;
    // True while a deploy is queued or running.
    bool isDeployActive() const;

    static std::string withHostAmdGidsEnv(const std::string& envFile,
                                          const std::optional<uint32_t>& videoGid,
                                          const std::optional<uint32_t>& renderGid);
    static std::string withHostDockerGidEnv(const std::string& envFile,
                                            const std::optional<uint32_t>& dockerGid);
    std::vector<ContainerStatus> getContainerStatuses() const;
    // False when a compose file defines no services (e.g. "services:\n  {}\n" rendered for a node
    // without assigned services); such a stack is deployed by stopping the previous one instead of up.
    static bool composeHasServices(const std::string& composeYml);
    // Services whose bind mounts come from files next to compose.yml (./caddy/certs, ./config, ...).
    static std::vector<std::string> servicesWithStackBindMounts(const std::string& composeYml);
    // Total size of the downloaded file from response headers dumped by curl -D: the total from
    // Content-Range of the last 206 response, else Content-Length of the last 200 response.
    // Redirect (3xx) blocks and error responses are ignored. Returns 0 when unknown.
    static uint64_t parseDownloadTotalBytes(const std::string& dumpedHeaders);
    // "9.0 GB", or "9.0 / 24.5 GB (37%) · 18.4 MB/s · ~14m left" when the total is known.
    static std::string formatDownloadProgress(uintmax_t bytes, uint64_t totalBytes, double speedBps);

    const std::filesystem::path& getStackDir() const;
    const std::filesystem::path& getPrevStackDir() const;

    // Local-build Hub stack from the Rueckgrat source at sourceUrl (kDefaultSourceUrl when empty).
    static StackFiles buildDefaultHubStack(const std::string& clusterName,
                                           const std::string& sourceUrl = kDefaultSourceUrl,
                                           const std::string& clusterId = {},
                                           const std::string& hubNodeId = {},
                                           const std::string& hubAgentToken = {},
                                           const std::string& hubHostname = {},
                                           const std::string& hubUrl = {});

private:
    struct SourceResult {
        bool ok = false;
        std::filesystem::path srcDir;
        std::string error;
        bool canceled = false;
    };

    struct ModelDownloadResult {
        bool ok = false;
        std::string error;
        bool canceled = false;
    };

    ApplyResult applyInternal(const StackFiles& files);
    ApplyResult applyLocked(const StackFiles& files);
    // Recreates the services bind-mounting files from the stack directory, so they pick up the new
    // directory after stack/ was replaced (a plain up -d keeps them on the renamed old directory).
    CommandRunner::Result recreateStackBindMountServices(const std::string& composeYml,
                                                         const std::string& composeFile);
    bool isCancelRequested() const;
    void markProgressCanceled(const std::string& revision);
    SourceResult prepareSource(const StackFiles& files) const;
    SourceResult downloadAndExtractSource(const StackFiles& files) const;
    ModelDownloadResult downloadModels(const StackFiles& files) const;

    static bool isHttpUrl(const std::string& value);
    static std::string safeDirName(const std::string& value);
    static std::string withSrcDirEnv(const std::string& envFile, const std::filesystem::path& srcDir);
    static std::string withHostAmdGidsEnv(const std::string& envFile);
    static std::string withHostDockerGidEnv(const std::string& envFile);
    static std::string tail(const std::string& text, size_t maxChars = 2000);
    static bool isSafeRelativePath(const std::filesystem::path& relPath);
    static bool isSafeModelsDir(const std::filesystem::path& modelsDir);
    static bool resolveModelTarget(const std::filesystem::path& modelsDir,
                                   const std::filesystem::path& relPath,
                                   std::filesystem::path& outTarget);
    static std::string formatByteSize(uintmax_t bytes);
    static bool writeFileAtomic(const std::filesystem::path& path,
                                const std::string& contents,
                                mode_t mode);

    void deployLoop();
    void beginDeployProgress(const std::string& revision);
    void setDeployPhase(const std::string& state, const std::string& message) const;
    // Like setDeployPhase, but also records determinate download progress (totalBytes 0 = unknown).
    void setDeployDownloadProgress(const std::string& state,
                                   const std::string& message,
                                   uint64_t bytes,
                                   uint64_t totalBytes,
                                   double speedBps) const;
    void finishDeployProgress(const ApplyResult& result);
    void appendDeployOutput(const std::string& chunk) const;
    void pushDeployLine(const std::string& line) const;
    void trimDeployLog() const;
    CommandRunner::Result runDeployCommand(const std::vector<std::string>& args,
                                           const std::filesystem::path& workingDir = {}) const;

    std::filesystem::path m_dataDir;
    std::filesystem::path m_stackDir;
    std::filesystem::path m_prevStackDir;
    std::filesystem::path m_stagingDir;
    std::filesystem::path m_srcRootDir;
    const CommandRunner& m_runner;
    const AgentState* m_state = nullptr;

    // Serializes apply() calls from any thread (deploy worker and HTTP bootstrap).
    std::mutex m_applyMutex;

    mutable std::mutex m_deployMutex;
    std::condition_variable m_deployCv;
    std::optional<StackFiles> m_pendingFiles;
    bool m_deployRunning = false;
    std::string m_runningRevision;
    int m_canceledRevision = 0;
    mutable CommandRunner::CancelHandle m_cancelHandle;
    std::function<void(const std::string& revision)> m_appliedRevisionCallback;
    bool m_deployStop = false;
    std::thread m_deployThread;

    mutable std::mutex m_progressMutex;
    mutable DeployProgress m_progress;
    mutable std::string m_partialLine;
    mutable bool m_inEscape = false;
    mutable int m_escapeLength = 0;
};

} // namespace rueckgrat::agent
