#include "node_identity.h"

#include <array>
#include <cstdio>
#include <fcntl.h>
#include <iomanip>
#include <memory>
#include <sstream>
#include <sys/stat.h>
#include <unistd.h>

#include <openssl/evp.h>
#include <openssl/pem.h>
#include <openssl/rand.h>

namespace rueckgrat::agent {

NodeIdentity::NodeIdentity(std::filesystem::path dataDir)
    : m_dataDir(std::move(dataDir)),
      m_certPath(m_dataDir / "node.crt"),
      m_keyPath(m_dataDir / "node.key") {}

bool NodeIdentity::loadOrCreate() {
    std::error_code ec;
    std::filesystem::create_directories(m_dataDir, ec);
    if (ec) {
        return false;
    }

    if (std::filesystem::exists(m_certPath, ec) && std::filesystem::exists(m_keyPath, ec)) {
        return loadExisting();
    }

    return generateNew();
}

const std::filesystem::path& NodeIdentity::getCertPath() const {
    return m_certPath;
}

const std::filesystem::path& NodeIdentity::getKeyPath() const {
    return m_keyPath;
}

const std::string& NodeIdentity::getCertFingerprint() const {
    return m_certFingerprint;
}

const std::string& NodeIdentity::getNodeId() const {
    return m_nodeId;
}

std::string NodeIdentity::computeCertFingerprint(const X509* cert) {
    if (cert == nullptr) {
        return {};
    }

    std::array<unsigned char, EVP_MAX_MD_SIZE> digest{};
    unsigned int digestLen = 0;
    if (X509_digest(cert, EVP_sha256(), digest.data(), &digestLen) != 1 || digestLen == 0) {
        return {};
    }

    std::ostringstream oss;
    oss << std::hex << std::setfill('0');
    for (unsigned int i = 0; i < digestLen; ++i) {
        oss << std::setw(2) << static_cast<unsigned int>(digest[i]);
    }
    return oss.str();
}

bool NodeIdentity::loadExisting() {
    struct FileCloser { void operator()(FILE* f) const { if (f) std::fclose(f); } };
    using FilePtr = std::unique_ptr<FILE, FileCloser>;
    using X509Ptr = std::unique_ptr<X509, decltype(&X509_free)>;
    using EvpKeyPtr = std::unique_ptr<EVP_PKEY, decltype(&EVP_PKEY_free)>;

    FilePtr keyFile(std::fopen(m_keyPath.c_str(), "r"));
    if (!keyFile) {
        return false;
    }
    EvpKeyPtr key(PEM_read_PrivateKey(keyFile.get(), nullptr, nullptr, nullptr), &EVP_PKEY_free);
    if (!key) {
        return false;
    }

    FilePtr certFile(std::fopen(m_certPath.c_str(), "r"));
    if (!certFile) {
        return false;
    }
    X509Ptr cert(PEM_read_X509(certFile.get(), nullptr, nullptr, nullptr), &X509_free);
    if (!cert) {
        return false;
    }

    m_certFingerprint = computeCertFingerprint(cert.get());
    if (m_certFingerprint.size() < 32) {
        return false;
    }
    m_nodeId = m_certFingerprint.substr(0, 32);
    return true;
}

bool NodeIdentity::generateNew() {
    using EvpKeyPtr = std::unique_ptr<EVP_PKEY, decltype(&EVP_PKEY_free)>;
    using X509Ptr = std::unique_ptr<X509, decltype(&X509_free)>;
    struct FileCloser { void operator()(FILE* f) const { if (f) std::fclose(f); } };
    using FilePtr = std::unique_ptr<FILE, FileCloser>;

    EvpKeyPtr key(EVP_EC_gen("P-256"), &EVP_PKEY_free);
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
    X509_NAME_add_entry_by_txt(
        name, "CN", MBSTRING_ASC,
        reinterpret_cast<const unsigned char*>("rueckgrat-agent"), -1, -1, 0);
    X509_set_issuer_name(cert.get(), name);

    if (X509_sign(cert.get(), key.get(), EVP_sha256()) == 0) {
        return false;
    }

    const int keyFd = ::open(m_keyPath.c_str(), O_WRONLY | O_CREAT | O_TRUNC, 0600);
    if (keyFd < 0) {
        return false;
    }
    FilePtr keyFile(::fdopen(keyFd, "w"));
    if (!keyFile) {
        ::close(keyFd);
        return false;
    }
    if (PEM_write_PrivateKey(keyFile.get(), key.get(), nullptr, nullptr, 0, nullptr, nullptr) != 1) {
        return false;
    }
    keyFile.reset();
    ::chmod(m_keyPath.c_str(), 0600);

    const int certFd = ::open(m_certPath.c_str(), O_WRONLY | O_CREAT | O_TRUNC, 0644);
    if (certFd < 0) {
        return false;
    }
    FilePtr certFile(::fdopen(certFd, "w"));
    if (!certFile) {
        ::close(certFd);
        return false;
    }
    if (PEM_write_X509(certFile.get(), cert.get()) != 1) {
        return false;
    }
    certFile.reset();

    m_certFingerprint = computeCertFingerprint(cert.get());
    if (m_certFingerprint.size() < 32) {
        return false;
    }
    m_nodeId = m_certFingerprint.substr(0, 32);
    return true;
}

} // namespace rueckgrat::agent
