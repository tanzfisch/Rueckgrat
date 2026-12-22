#pragma once

#include <atomic>
#include <filesystem>
#include <functional>
#include <mutex>
#include <string>
#include <sys/types.h>
#include <vector>

namespace rueckgrat::agent {

class CommandRunner {
public:
    struct Result {
        int exitCode = -1;
        std::string output;
        bool canceled = false;
    };

    // Thread-safe cancellation handle for an active child process group.
    class CancelHandle {
    public:
        void cancel();
        void reset();
        bool isCanceled() const;

        void setActivePgid(pid_t pgid);
        void clearActivePgid(pid_t pgid);

    private:
        std::atomic<bool> m_canceled{false};
        mutable std::mutex m_mutex;
        pid_t m_activePgid = -1;
    };

    // Called with each chunk of combined stdout/stderr as it is produced.
    using OutputCallback = std::function<void(const std::string& chunk)>;

    virtual ~CommandRunner() = default;

    virtual Result run(const std::vector<std::string>& args,
                       const std::filesystem::path& workingDir = {}) const;

    // Like run(), but streams output to onOutput while the command is still running
    // and optionally supports canceling the child process group via cancelHandle.
    // Test runners that override run() should override this too.
    virtual Result runStreaming(const std::vector<std::string>& args,
                                const std::filesystem::path& workingDir,
                                const OutputCallback& onOutput,
                                CancelHandle* cancelHandle = nullptr) const;
};

} // namespace rueckgrat::agent
