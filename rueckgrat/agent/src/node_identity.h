#pragma once

#include <filesystem>
#include <string>

#include <openssl/x509.h>

namespace rueckgrat::agent {

class NodeIdentity {
public:
    explicit NodeIdentity(std::filesystem::path dataDir);

    bool loadOrCreate();

    const std::filesystem::path& getCertPath() const;
    const std::filesystem::path& getKeyPath() const;
    const std::string& getCertFingerprint() const;
    const std::string& getNodeId() const;

    static std::string computeCertFingerprint(const X509* cert);

private:
    bool loadExisting();
    bool generateNew();

    std::filesystem::path m_dataDir;
    std::filesystem::path m_certPath;
    std::filesystem::path m_keyPath;
    std::string m_certFingerprint;
    std::string m_nodeId;
};

} // namespace rueckgrat::agent
