#include "agent_state.h"

#include <cerrno>
#include <fcntl.h>
#include <fstream>
#include <sys/stat.h>
#include <unistd.h>

namespace rueckgrat::agent {

AgentState::AgentState(std::filesystem::path filePath)
    : m_filePath(std::move(filePath)) {}

bool AgentState::load() {
    std::error_code ec;
    if (!std::filesystem::exists(m_filePath, ec)) {
        return false;
    }

    std::ifstream input(m_filePath);
    if (!input.is_open()) {
        return false;
    }

    try {
        nlohmann::json data;
        input >> data;
        return fromJson(data);
    } catch (const std::exception&) {
        return false;
    }
}

bool AgentState::save() const {
    std::string serialized;
    {
        std::lock_guard<std::mutex> lock(m_mutex);
        serialized = toJsonLocked().dump(2) + "\n";
    }

    std::error_code ec;
    const auto parent = m_filePath.parent_path();
    if (!parent.empty()) {
        std::filesystem::create_directories(parent, ec);
        if (ec) {
            return false;
        }
    }

    auto tmpPath = m_filePath;
    tmpPath += ".tmp";

    const int fd = ::open(tmpPath.c_str(), O_WRONLY | O_CREAT | O_TRUNC, 0600);
    if (fd < 0) {
        return false;
    }

    const char* ptr = serialized.data();
    size_t remaining = serialized.size();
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

    if (::fsync(fd) != 0) {
        ::close(fd);
        std::filesystem::remove(tmpPath, ec);
        return false;
    }

    if (::close(fd) != 0) {
        std::filesystem::remove(tmpPath, ec);
        return false;
    }

    std::filesystem::rename(tmpPath, m_filePath, ec);
    if (ec) {
        std::filesystem::remove(tmpPath, ec);
        return false;
    }

    return true;
}

AgentState::Mode AgentState::getMode() const {
    std::lock_guard<std::mutex> lock(m_mutex);
    return m_mode;
}

void AgentState::setMode(Mode mode) {
    std::lock_guard<std::mutex> lock(m_mutex);
    m_mode = mode;
}

std::string AgentState::getNodeId() const {
    std::lock_guard<std::mutex> lock(m_mutex);
    return m_nodeId;
}

void AgentState::setNodeId(std::string nodeId) {
    std::lock_guard<std::mutex> lock(m_mutex);
    m_nodeId = std::move(nodeId);
}

std::string AgentState::getClusterId() const {
    std::lock_guard<std::mutex> lock(m_mutex);
    return m_clusterId;
}

std::string AgentState::getClusterName() const {
    std::lock_guard<std::mutex> lock(m_mutex);
    return m_clusterName;
}

std::string AgentState::getHubUrl() const {
    std::lock_guard<std::mutex> lock(m_mutex);
    return m_hubUrl;
}

std::string AgentState::getHubCertFingerprint() const {
    std::lock_guard<std::mutex> lock(m_mutex);
    return m_hubCertFingerprint;
}

std::string AgentState::getAuthToken() const {
    std::lock_guard<std::mutex> lock(m_mutex);
    return m_authToken;
}

std::string AgentState::getAppliedRevision() const {
    std::lock_guard<std::mutex> lock(m_mutex);
    return m_appliedRevision;
}

void AgentState::setAppliedRevision(std::string revision) {
    std::lock_guard<std::mutex> lock(m_mutex);
    m_appliedRevision = std::move(revision);
}

void AgentState::setHubEndpoint(std::string hubUrl, std::string hubCertFingerprint) {
    std::lock_guard<std::mutex> lock(m_mutex);
    m_hubUrl = std::move(hubUrl);
    m_hubCertFingerprint = std::move(hubCertFingerprint);
}

void AgentState::configureAsHub(std::string clusterId,
                                std::string clusterName,
                                std::string hubUrl,
                                std::string hubCertFingerprint,
                                std::string authToken) {
    std::lock_guard<std::mutex> lock(m_mutex);
    m_mode = Mode::Hub;
    m_clusterId = std::move(clusterId);
    m_clusterName = std::move(clusterName);
    m_hubUrl = std::move(hubUrl);
    m_hubCertFingerprint = std::move(hubCertFingerprint);
    m_authToken = std::move(authToken);
}

void AgentState::configureAsWorker(std::string clusterId,
                                   std::string clusterName,
                                   std::string hubUrl,
                                   std::string hubCertFingerprint,
                                   std::string authToken) {
    std::lock_guard<std::mutex> lock(m_mutex);
    m_mode = Mode::Worker;
    m_clusterId = std::move(clusterId);
    m_clusterName = std::move(clusterName);
    m_hubUrl = std::move(hubUrl);
    m_hubCertFingerprint = std::move(hubCertFingerprint);
    m_authToken = std::move(authToken);
}

void AgentState::resetToUnpaired() {
    std::lock_guard<std::mutex> lock(m_mutex);
    m_mode = Mode::Unpaired;
    m_clusterId.clear();
    m_clusterName.clear();
    m_hubUrl.clear();
    m_hubCertFingerprint.clear();
    m_authToken.clear();
    m_appliedRevision.clear();
}

nlohmann::json AgentState::toJson() const {
    std::lock_guard<std::mutex> lock(m_mutex);
    return toJsonLocked();
}

nlohmann::json AgentState::toJsonLocked() const {
    return nlohmann::json{
        {"mode", modeToString(m_mode)},
        {"node_id", m_nodeId},
        {"cluster_id", m_clusterId},
        {"cluster_name", m_clusterName},
        {"hub_url", m_hubUrl},
        {"hub_cert_fingerprint", m_hubCertFingerprint},
        {"auth_token", m_authToken},
        {"applied_revision", m_appliedRevision}
    };
}

bool AgentState::fromJson(const nlohmann::json& data) {
    if (!data.is_object()) {
        return false;
    }

    std::lock_guard<std::mutex> lock(m_mutex);
    m_mode = modeFromString(data.value("mode", std::string("unpaired")));
    m_nodeId = data.value("node_id", std::string{});
    m_clusterId = data.value("cluster_id", std::string{});
    m_clusterName = data.value("cluster_name", std::string{});
    m_hubUrl = data.value("hub_url", std::string{});
    m_hubCertFingerprint = data.value("hub_cert_fingerprint", std::string{});
    m_authToken = data.value("auth_token", std::string{});
    m_appliedRevision = data.value("applied_revision", std::string{});
    return true;
}

std::string AgentState::modeToString(Mode mode) {
    switch (mode) {
        case Mode::Unpaired:
            return "unpaired";
        case Mode::Hub:
            return "hub";
        case Mode::Worker:
            return "worker";
    }
    return "unpaired";
}

AgentState::Mode AgentState::modeFromString(const std::string& value) {
    if (value == "hub") {
        return Mode::Hub;
    }
    if (value == "worker") {
        return Mode::Worker;
    }
    return Mode::Unpaired;
}

} // namespace rueckgrat::agent
