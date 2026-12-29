#include "hub_client.h"

#include <algorithm>
#include <array>
#include <cctype>
#include <cstring>
#include <memory>
#include <netdb.h>
#include <sstream>
#include <sys/socket.h>
#include <sys/time.h>
#include <unistd.h>

#include <httplib.h>
#include <nlohmann/json.hpp>
#include <openssl/err.h>
#include <openssl/ssl.h>

namespace rueckgrat::agent {

namespace {
HubClient::HeartbeatResponse makeErrorResponse(std::string error) {
    HubClient::HeartbeatResponse res;
    res.error = std::move(error);
    return res;
}
} // namespace

HubClient::HubClient(const AgentState& state, const NodeIdentity& identity)
    : m_state(state),
      m_identity(identity) {}

HubClient::HeartbeatResponse HubClient::sendHeartbeat(
    const HardwareProbe::Snapshot& hardware,
    const std::vector<StackManager::ContainerStatus>& containers,
    const std::vector<LanDiscovery::Peer>& discoveredPeers,
    const StackManager::DeployProgress& deploy,
    const std::string& lastError) const {
    const std::string hubUrl = m_state.getHubUrl();
    const std::string token = m_state.getAuthToken();
    const std::string expectedFp = toLowerHex(m_state.getHubCertFingerprint());

    const ParsedUrl parsed = parseUrl(hubUrl);
    if (!parsed.valid) {
        return makeErrorResponse("Invalid hub_url");
    }

    nlohmann::json containerArray = nlohmann::json::array();
    for (const auto& c : containers) {
        containerArray.push_back(c.toJson());
    }

    nlohmann::json peerArray = nlohmann::json::array();
    for (const auto& p : discoveredPeers) {
        peerArray.push_back(p.toJson());
    }

    const nlohmann::json payload = {
        {"node_id", m_identity.getNodeId()},
        {"hostname", LanDiscovery::getLocalHostname()},
        {"agent_version", RUECKGRAT_AGENT_VERSION},
        {"applied_revision", m_state.getAppliedRevision()},
        {"hardware", hardware.toJson()},
        {"containers", std::move(containerArray)},
        {"discovered_peers", std::move(peerArray)},
        {"deploy", deploy.toJson()},
        {"last_error", lastError}
    };

    const std::string endpoint = parsed.basePath + "/api/cluster/heartbeat";
    const std::string body = payload.dump();

    if (parsed.isHttps) {
        if (expectedFp.size() != 64) {
            return makeErrorResponse("Missing or invalid pinned hub_cert_fingerprint");
        }
        return sendPinnedHttpsPost(parsed, endpoint, token, expectedFp, body);
    }

    httplib::Client client(parsed.host, parsed.port);
    client.set_connection_timeout(10, 0);
    client.set_read_timeout(15, 0);

    httplib::Headers headers = {{"Authorization", "Bearer " + token}};
    const auto res = client.Post(endpoint, headers, body, "application/json");
    if (!res) {
        return makeErrorResponse("HTTP request to Hub failed");
    }
    return parseHeartbeatResponse(res->body, res->status);
}

HubClient::HeartbeatResponse HubClient::parseHeartbeatResponse(const std::string& body,
                                                               int httpStatus) {
    HeartbeatResponse result;
    result.httpStatus = httpStatus;

    if (httpStatus < 200 || httpStatus >= 300) {
        result.error = "Hub returned HTTP " + std::to_string(httpStatus);
        return result;
    }

    if (body.empty()) {
        result.ok = true;
        return result;
    }

    nlohmann::json data;
    try {
        data = nlohmann::json::parse(body);
    } catch (const std::exception&) {
        result.error = "Invalid JSON in Hub heartbeat response";
        return result;
    }

    if (!data.is_object()) {
        result.error = "Unexpected heartbeat response format";
        return result;
    }

    if (data.contains("desired_stack") && data["desired_stack"].is_object()) {
        const auto& stackJson = data["desired_stack"];
        StackManager::StackFiles stack;
        stack.revision = stackJson.value("revision", std::string{});
        stack.composeYml = stackJson.value("compose_yml", std::string{});
        stack.envFile = stackJson.value("env_file", std::string{});
        stack.sourceUrl = stackJson.value("source_url", std::string{});
        stack.sourceSha256 = stackJson.value("source_sha256", std::string{});
        if (stackJson.contains("extra_files") && stackJson["extra_files"].is_object()) {
            for (const auto& [k, v] : stackJson["extra_files"].items()) {
                if (v.is_string()) {
                    stack.extraFiles[k] = v.get<std::string>();
                }
            }
        }
        stack.modelsDir = stackJson.value("models_dir", std::string{});
        stack.hfToken = stackJson.value("hf_token", std::string{});
        if (stackJson.contains("model_downloads") && stackJson["model_downloads"].is_array()) {
            for (const auto& item : stackJson["model_downloads"]) {
                if (!item.is_object()) {
                    continue;
                }
                StackManager::ModelDownload dl;
                dl.modelId = item.value("model_id", std::string{});
                dl.url = item.value("url", std::string{});
                dl.relPath = item.value("rel_path", std::string{});
                dl.useHfAuth = item.value("use_hf_auth", false);
                if (!dl.url.empty() && !dl.relPath.empty()) {
                    stack.modelDownloads.push_back(std::move(dl));
                }
            }
        }
        if (!stack.composeYml.empty()) {
            result.desiredStack = std::move(stack);
        }
    }

    if (data.contains("agent_update") && data["agent_update"].is_object()) {
        const auto& updJson = data["agent_update"];
        SelfUpdater::UpdateDirective directive;
        directive.version = updJson.value("version", std::string{});
        directive.downloadUrl = updJson.value("download_url", std::string{});
        directive.sha256 = updJson.value("sha256", std::string{});
        if (!directive.version.empty() && !directive.downloadUrl.empty()) {
            result.updateDirective = std::move(directive);
        }
    }

    if (data.contains("cancel_revision") && data["cancel_revision"].is_number_integer()) {
        const int rev = data["cancel_revision"].get<int>();
        if (rev > 0) {
            result.cancelRevision = rev;
        }
    }

    if (data.contains("container_commands") && data["container_commands"].is_array()) {
        for (const auto& item : data["container_commands"]) {
            if (!item.is_object()) {
                continue;
            }
            ContainerCommand cmd;
            cmd.service = item.value("service", std::string{});
            cmd.action = item.value("action", std::string{});
            if (!cmd.service.empty() && (cmd.action == "start" || cmd.action == "stop")) {
                result.containerCommands.push_back(std::move(cmd));
            }
        }
    }

    if (data.contains("hub_endpoint") && data["hub_endpoint"].is_object()) {
        const auto& epJson = data["hub_endpoint"];
        HubEndpoint ep;
        ep.hubUrl = epJson.value("hub_url", std::string{});
        ep.hubCertFingerprint = toLowerHex(epJson.value("hub_cert_fingerprint", std::string{}));
        if (!ep.hubUrl.empty() && ep.hubCertFingerprint.size() == 64) {
            result.hubEndpoint = std::move(ep);
        }
    }

    result.ok = true;
    return result;
}

HubClient::ParsedUrl HubClient::parseUrl(const std::string& url) {
    ParsedUrl parsed;
    const auto schemePos = url.find("://");
    if (schemePos == std::string::npos) {
        return parsed;
    }

    const std::string scheme = url.substr(0, schemePos);
    if (scheme == "https") {
        parsed.isHttps = true;
        parsed.port = 443;
    } else if (scheme == "http") {
        parsed.isHttps = false;
        parsed.port = 80;
    } else {
        return parsed;
    }

    const size_t hostStart = schemePos + 3;
    const size_t pathPos = url.find('/', hostStart);
    const std::string authority = (pathPos == std::string::npos)
        ? url.substr(hostStart)
        : url.substr(hostStart, pathPos - hostStart);

    if (pathPos != std::string::npos) {
        parsed.basePath = url.substr(pathPos);
        while (!parsed.basePath.empty() && parsed.basePath.back() == '/') {
            parsed.basePath.pop_back();
        }
    }

    if (authority.empty()) {
        return parsed;
    }

    const size_t colonPos = authority.rfind(':');
    if (colonPos != std::string::npos) {
        parsed.host = authority.substr(0, colonPos);
        try {
            const int portNum = std::stoi(authority.substr(colonPos + 1));
            if (portNum <= 0 || portNum > 65535) {
                return parsed;
            }
            parsed.port = static_cast<uint16_t>(portNum);
        } catch (const std::exception&) {
            return parsed;
        }
    } else {
        parsed.host = authority;
    }

    parsed.valid = !parsed.host.empty();
    return parsed;
}

std::string HubClient::toLowerHex(std::string value) {
    std::transform(value.begin(), value.end(), value.begin(), [](unsigned char c) {
        return static_cast<char>(std::tolower(c));
    });
    return value;
}

HubClient::HeartbeatResponse HubClient::sendPinnedHttpsPost(
    const ParsedUrl& url,
    const std::string& path,
    const std::string& authToken,
    const std::string& expectedFingerprint,
    const std::string& jsonBody) const {
    addrinfo hints{};
    hints.ai_family = AF_UNSPEC;
    hints.ai_socktype = SOCK_STREAM;

    addrinfo* addrs = nullptr;
    const std::string portStr = std::to_string(url.port);
    if (::getaddrinfo(url.host.c_str(), portStr.c_str(), &hints, &addrs) != 0 || addrs == nullptr) {
        return makeErrorResponse("Failed to resolve Hub host: " + url.host);
    }

    int sock = -1;
    for (addrinfo* rp = addrs; rp != nullptr; rp = rp->ai_next) {
        sock = ::socket(rp->ai_family, rp->ai_socktype, rp->ai_protocol);
        if (sock < 0) {
            continue;
        }
        timeval tv{};
        tv.tv_sec = 10;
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
        return makeErrorResponse("Failed to connect to Hub");
    }

    using SslCtxPtr = std::unique_ptr<SSL_CTX, decltype(&SSL_CTX_free)>;
    using SslPtr = std::unique_ptr<SSL, decltype(&SSL_free)>;
    using X509Ptr = std::unique_ptr<X509, decltype(&X509_free)>;

    SslCtxPtr ctx(SSL_CTX_new(TLS_client_method()), &SSL_CTX_free);
    if (!ctx) {
        ::close(sock);
        return makeErrorResponse("Failed to create TLS context");
    }

    SslPtr ssl(SSL_new(ctx.get()), &SSL_free);
    if (!ssl) {
        ::close(sock);
        return makeErrorResponse("Failed to create SSL handle");
    }

    SSL_set_tlsext_host_name(ssl.get(), url.host.c_str());
    SSL_set_fd(ssl.get(), sock);

    if (SSL_connect(ssl.get()) != 1) {
        ::close(sock);
        return makeErrorResponse("TLS handshake with Hub failed");
    }

    X509Ptr peerCert(SSL_get1_peer_certificate(ssl.get()), &X509_free);
    if (!peerCert) {
        SSL_shutdown(ssl.get());
        ::close(sock);
        return makeErrorResponse("Hub presented no TLS certificate");
    }

    const std::string actualFp = NodeIdentity::computeCertFingerprint(peerCert.get());
    if (actualFp != expectedFingerprint) {
        SSL_shutdown(ssl.get());
        ::close(sock);
        HeartbeatResponse res;
        res.error = "Hub TLS certificate fingerprint mismatch";
        res.certMismatch = true;
        return res;
    }

    std::ostringstream req;
    req << "POST " << path << " HTTP/1.1\r\n"
        << "Host: " << url.host << ":" << url.port << "\r\n"
        << "Authorization: Bearer " << authToken << "\r\n"
        << "Content-Type: application/json\r\n"
        << "Content-Length: " << jsonBody.size() << "\r\n"
        << "Connection: close\r\n\r\n"
        << jsonBody;

    const std::string rawReq = req.str();
    size_t totalSent = 0;
    while (totalSent < rawReq.size()) {
        const int written = SSL_write(
            ssl.get(),
            rawReq.data() + totalSent,
            static_cast<int>(rawReq.size() - totalSent));
        if (written <= 0) {
            SSL_shutdown(ssl.get());
            ::close(sock);
            return makeErrorResponse("Failed to write heartbeat request");
        }
        totalSent += static_cast<size_t>(written);
    }

    std::string rawResp;
    std::array<char, 4096> buf{};
    for (;;) {
        const int n = SSL_read(ssl.get(), buf.data(), static_cast<int>(buf.size()));
        if (n > 0) {
            rawResp.append(buf.data(), static_cast<size_t>(n));
        } else {
            break;
        }
    }

    SSL_shutdown(ssl.get());
    ::close(sock);

    const auto headerEnd = rawResp.find("\r\n\r\n");
    if (headerEnd == std::string::npos) {
        return makeErrorResponse("Malformed HTTP response from Hub");
    }

    const auto firstLineEnd = rawResp.find("\r\n");
    const std::string statusLine = rawResp.substr(0, firstLineEnd);
    std::istringstream statusStream(statusLine);
    std::string httpVer;
    int statusCode = 0;
    statusStream >> httpVer >> statusCode;

    const std::string respBody = rawResp.substr(headerEnd + 4);
    return parseHeartbeatResponse(respBody, statusCode);
}

bool HubClient::verifyPinnedHttpsEndpoint(const std::string& hubUrl,
                                          const std::string& expectedFingerprint) const {
    const ParsedUrl parsed = parseUrl(hubUrl);
    const std::string expected = toLowerHex(expectedFingerprint);
    if (!parsed.valid || !parsed.isHttps || expected.size() != 64) {
        return false;
    }

    addrinfo hints{};
    hints.ai_family = AF_UNSPEC;
    hints.ai_socktype = SOCK_STREAM;

    addrinfo* addrs = nullptr;
    const std::string portStr = std::to_string(parsed.port);
    if (::getaddrinfo(parsed.host.c_str(), portStr.c_str(), &hints, &addrs) != 0 || addrs == nullptr) {
        return false;
    }

    int sock = -1;
    for (addrinfo* rp = addrs; rp != nullptr; rp = rp->ai_next) {
        sock = ::socket(rp->ai_family, rp->ai_socktype, rp->ai_protocol);
        if (sock < 0) {
            continue;
        }
        timeval tv{};
        tv.tv_sec = 5;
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
        return false;
    }

    using SslCtxPtr = std::unique_ptr<SSL_CTX, decltype(&SSL_CTX_free)>;
    using SslPtr = std::unique_ptr<SSL, decltype(&SSL_free)>;
    using X509Ptr = std::unique_ptr<X509, decltype(&X509_free)>;

    SslCtxPtr ctx(SSL_CTX_new(TLS_client_method()), &SSL_CTX_free);
    if (!ctx) {
        ::close(sock);
        return false;
    }
    SslPtr ssl(SSL_new(ctx.get()), &SSL_free);
    if (!ssl) {
        ::close(sock);
        return false;
    }
    SSL_set_tlsext_host_name(ssl.get(), parsed.host.c_str());
    SSL_set_fd(ssl.get(), sock);

    bool matched = false;
    if (SSL_connect(ssl.get()) == 1) {
        X509Ptr peerCert(SSL_get1_peer_certificate(ssl.get()), &X509_free);
        if (peerCert) {
            matched = (NodeIdentity::computeCertFingerprint(peerCert.get()) == expected);
        }
        SSL_shutdown(ssl.get());
    }
    ::close(sock);
    return matched;
}

} // namespace rueckgrat::agent
