#include "command_runner.h"

#include <array>
#include <cerrno>
#include <chrono>
#include <csignal>
#include <poll.h>
#include <sys/wait.h>
#include <thread>
#include <unistd.h>

namespace rueckgrat::agent {

void CommandRunner::CancelHandle::cancel() {
    pid_t pgid = -1;
    {
        std::lock_guard<std::mutex> lock(m_mutex);
        m_canceled.store(true, std::memory_order_release);
        pgid = m_activePgid;
    }
    if (pgid > 0) {
        ::kill(-pgid, SIGTERM);
    }
}

void CommandRunner::CancelHandle::reset() {
    std::lock_guard<std::mutex> lock(m_mutex);
    m_canceled.store(false, std::memory_order_release);
}

bool CommandRunner::CancelHandle::isCanceled() const {
    return m_canceled.load(std::memory_order_acquire);
}

void CommandRunner::CancelHandle::setActivePgid(pid_t pgid) {
    bool alreadyCanceled = false;
    {
        std::lock_guard<std::mutex> lock(m_mutex);
        m_activePgid = pgid;
        alreadyCanceled = m_canceled.load(std::memory_order_acquire);
    }
    if (alreadyCanceled && pgid > 0) {
        ::kill(-pgid, SIGTERM);
    }
}

void CommandRunner::CancelHandle::clearActivePgid(pid_t pgid) {
    std::lock_guard<std::mutex> lock(m_mutex);
    if (m_activePgid == pgid) {
        m_activePgid = -1;
    }
}

namespace {

CommandRunner::Result executeCommand(const std::vector<std::string>& args,
                                     const std::filesystem::path& workingDir,
                                     const CommandRunner::OutputCallback& onOutput,
                                     CommandRunner::CancelHandle* cancelHandle) {
    CommandRunner::Result result;
    if (args.empty()) {
        return result;
    }
    if (cancelHandle != nullptr && cancelHandle->isCanceled()) {
        result.canceled = true;
        return result;
    }

    int pipeFd[2] = {-1, -1};
    if (::pipe(pipeFd) != 0) {
        return result;
    }

    const pid_t pid = ::fork();
    if (pid < 0) {
        ::close(pipeFd[0]);
        ::close(pipeFd[1]);
        return result;
    }

    if (pid == 0) {
        // Place the child in its own process group so cancel() kills the entire tree.
        ::setpgid(0, 0);
        ::close(pipeFd[0]);
        ::dup2(pipeFd[1], STDOUT_FILENO);
        ::dup2(pipeFd[1], STDERR_FILENO);
        ::close(pipeFd[1]);

        if (!workingDir.empty()) {
            if (::chdir(workingDir.c_str()) != 0) {
                ::_exit(127);
            }
        }

        std::vector<char*> argv;
        argv.reserve(args.size() + 1);
        for (const auto& arg : args) {
            argv.push_back(const_cast<char*>(arg.c_str()));
        }
        argv.push_back(nullptr);

        ::execvp(argv[0], argv.data());
        ::_exit(127);
    }

    ::setpgid(pid, pid);
    ::close(pipeFd[1]);
    if (cancelHandle != nullptr) {
        cancelHandle->setActivePgid(pid);
    }

    std::array<char, 4096> buffer{};
    bool cancelNoticed = false;
    bool sigkillSent = false;
    auto cancelTime = std::chrono::steady_clock::time_point{};

    struct pollfd pfd {};
    pfd.fd = pipeFd[0];
    pfd.events = POLLIN;

    for (;;) {
        if (cancelHandle != nullptr && cancelHandle->isCanceled()) {
            if (!cancelNoticed) {
                cancelNoticed = true;
                cancelTime = std::chrono::steady_clock::now();
                ::kill(-pid, SIGTERM);
            } else if (!sigkillSent
                       && std::chrono::steady_clock::now() - cancelTime >= std::chrono::milliseconds(500)) {
                sigkillSent = true;
                ::kill(-pid, SIGKILL);
            }
        }

        const int pr = ::poll(&pfd, 1, 50);
        if (pr > 0) {
            if ((pfd.revents & (POLLIN | POLLHUP)) != 0) {
                const ssize_t bytesRead = ::read(pipeFd[0], buffer.data(), buffer.size());
                if (bytesRead > 0) {
                    result.output.append(buffer.data(), static_cast<size_t>(bytesRead));
                    if (onOutput) {
                        onOutput(std::string(buffer.data(), static_cast<size_t>(bytesRead)));
                    }
                } else if (bytesRead == 0) {
                    break;
                } else if (errno != EINTR) {
                    break;
                }
            } else if ((pfd.revents & (POLLERR | POLLNVAL)) != 0) {
                break;
            }
        } else if (pr < 0 && errno != EINTR) {
            break;
        }
    }
    ::close(pipeFd[0]);

    int status = 0;
    bool reaped = false;
    for (;;) {
        if (cancelHandle != nullptr && cancelHandle->isCanceled()) {
            if (!cancelNoticed) {
                cancelNoticed = true;
                cancelTime = std::chrono::steady_clock::now();
                ::kill(-pid, SIGTERM);
            }
            const pid_t w = ::waitpid(pid, &status, WNOHANG);
            if (w == pid) {
                reaped = true;
                break;
            }
            if (w < 0) {
                if (errno == EINTR) {
                    continue;
                }
                break;
            }
            if (!sigkillSent
                && std::chrono::steady_clock::now() - cancelTime >= std::chrono::milliseconds(500)) {
                sigkillSent = true;
                ::kill(-pid, SIGKILL);
            }
            std::this_thread::sleep_for(std::chrono::milliseconds(20));
        } else {
            const pid_t w = ::waitpid(pid, &status, 0);
            if (w == pid) {
                reaped = true;
                break;
            }
            if (w < 0 && errno != EINTR) {
                break;
            }
        }
    }

    if (cancelHandle != nullptr) {
        cancelHandle->clearActivePgid(pid);
        if (cancelHandle->isCanceled()) {
            result.canceled = true;
        }
    }

    if (reaped && WIFEXITED(status)) {
        result.exitCode = WEXITSTATUS(status);
    } else {
        result.exitCode = -1;
    }

    return result;
}

} // namespace

CommandRunner::Result CommandRunner::run(const std::vector<std::string>& args,
                                         const std::filesystem::path& workingDir) const {
    return executeCommand(args, workingDir, {}, nullptr);
}

CommandRunner::Result CommandRunner::runStreaming(const std::vector<std::string>& args,
                                                  const std::filesystem::path& workingDir,
                                                  const OutputCallback& onOutput,
                                                  CancelHandle* cancelHandle) const {
    return executeCommand(args, workingDir, onOutput, cancelHandle);
}

} // namespace rueckgrat::agent
