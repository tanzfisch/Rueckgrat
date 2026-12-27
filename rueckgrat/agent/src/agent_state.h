#pragma once

#include <filesystem>
#include <mutex>
#include <string>

#include <nlohmann/json.hpp>

namespace rueckgrat::agent {

class AgentState {
public:
    enum class Mode {
        Unpaired,
        Hub,
        Worker
    };

    explicit AgentState(std::filesystem::path filePath);

    bool load();
    bool save() const;

    Mode getMode() const;
    void setMode(Mode mode);

    std::string getNodeId() const;
    void setNodeId(std::string nodeId);

    std::string getClusterId() const;
    std::string getClusterName() const;
    std::string getHubUrl() const;
    std::string getHubCertFingerprint() const;
    std::string getAuthToken() const;

    std::string getAppliedRevision() const;
    void setAppliedRevision(std::string revision);
    void setHubEndpoint(std::string hubUrl, std::string hubCertFingerprint);

    void configureAsHub(std::string clusterId,
                        std::string clusterName,
                        std::string hubUrl,
                        std::string hubCertFingerprint,
                        std::string authToken);

    void configureAsWorker(std::string clusterId,
                           std::string clusterName,
                           std::string hubUrl,
                           std::string hubCertFingerprint,
                           std::string authToken);

    void resetToUnpaired();

    nlohmann::json toJson() const;
    bool fromJson(const nlohmann::json& data);

    static std::string modeToString(Mode mode);
    static Mode modeFromString(const std::string& value);

private:
    nlohmann::json toJsonLocked() const;

    std::filesystem::path m_filePath;
    mutable std::mutex m_mutex;

    Mode m_mode = Mode::Unpaired;
    std::string m_nodeId;
    std::string m_clusterId;
    std::string m_clusterName;
    std::string m_hubUrl;
    std::string m_hubCertFingerprint;
    std::string m_authToken;
    std::string m_appliedRevision;
};

} // namespace rueckgrat::agent
