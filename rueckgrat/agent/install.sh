#!/usr/bin/env bash
set -euo pipefail

AGENT_BIN="/usr/local/bin/rueckgrat-agent"
DATA_DIR="/var/lib/rueckgrat-agent"
SERVICE_FILE="/etc/systemd/system/rueckgrat-agent.service"
AGENT_PORT="${RUECKGRAT_AGENT_PORT:-8443}"
RELEASE_URL="${RUECKGRAT_AGENT_URL:-}"
RELEASE_SHA256="${RUECKGRAT_AGENT_SHA256:-}"
RELEASE_TAG="${RUECKGRAT_AGENT_TAG:-}"
REPO="${RUECKGRAT_REPO:-tanzfisch/Rueckgrat}"
# empty when the script is piped into bash (curl ... | sudo bash)
SCRIPT_PATH="${BASH_SOURCE[0]:-}"

TMP_DIR=""
cleanup() {
    if [[ -n "${TMP_DIR}" ]]; then
        rm -rf "${TMP_DIR}"
    fi
}
trap cleanup EXIT

require_download_tools() {
    local tool
    for tool in curl sha256sum; do
        if ! command -v "${tool}" >/dev/null 2>&1; then
            echo "${tool} is required to download rueckgrat-agent. Install it and run this installer again." >&2
            exit 1
        fi
    done
}

# download_agent <url> <sha256 or empty>
download_agent() {
    local url="$1"
    local expected="$2"
    require_download_tools
    TMP_DIR="$(mktemp -d)"
    echo "==> Downloading rueckgrat-agent from ${url}..."
    if ! curl -fsSL "${url}" -o "${TMP_DIR}/rueckgrat-agent"; then
        echo "Could not download rueckgrat-agent from ${url}" >&2
        exit 1
    fi
    if [[ -n "${expected}" ]]; then
        echo "==> Checking SHA-256..."
        if ! echo "${expected}  ${TMP_DIR}/rueckgrat-agent" | sha256sum -c --quiet -; then
            echo "SHA-256 check failed for ${url}; not installing." >&2
            exit 1
        fi
    fi
    install -m 0755 "${TMP_DIR}/rueckgrat-agent" "${AGENT_BIN}"
}

# download the prebuilt binary and its .sha256 from a GitHub release
download_release_agent() {
    local arch name url expected
    arch="$(uname -m)"
    case "${arch}" in
        x86_64|aarch64) ;;
        *)
            echo "Unsupported CPU architecture '${arch}'. Prebuilt rueckgrat-agent binaries exist for x86_64 and aarch64; build from source instead." >&2
            exit 1
            ;;
    esac
    name="rueckgrat-agent-linux-${arch}"
    if [[ -n "${RELEASE_TAG}" ]]; then
        url="https://github.com/${REPO}/releases/download/${RELEASE_TAG}/${name}"
    else
        url="https://github.com/${REPO}/releases/latest/download/${name}"
    fi
    require_download_tools
    TMP_DIR="$(mktemp -d)"
    echo "==> Downloading ${name} from ${url}..."
    if ! curl -fsSL "${url}" -o "${TMP_DIR}/${name}"; then
        echo "Could not download ${name} from ${url}. Is there a release with the agent binaries?" >&2
        exit 1
    fi
    if ! curl -fsSL "${url}.sha256" -o "${TMP_DIR}/${name}.sha256"; then
        echo "Could not download the checksum ${url}.sha256" >&2
        exit 1
    fi
    expected="$(awk 'NR == 1 { print $1 }' "${TMP_DIR}/${name}.sha256")"
    if [[ ! "${expected}" =~ ^[0-9a-fA-F]{64}$ ]]; then
        echo "The checksum file ${url}.sha256 does not contain a SHA-256 hash." >&2
        exit 1
    fi
    echo "==> Checking SHA-256..."
    if ! echo "${expected}  ${TMP_DIR}/${name}" | sha256sum -c --quiet -; then
        echo "SHA-256 check failed for ${name}; not installing." >&2
        exit 1
    fi
    install -m 0755 "${TMP_DIR}/${name}" "${AGENT_BIN}"
}

if [[ "$(id -u)" -ne 0 ]]; then
    echo "Please run as root (e.g. sudo ./install.sh)" >&2
    exit 1
fi

echo "==> Checking Docker..."
if ! command -v docker >/dev/null 2>&1; then
    echo "Installing Docker..."
    if ! command -v curl >/dev/null 2>&1; then
        echo "curl is required to install Docker. Install curl and run this installer again." >&2
        exit 1
    fi
    curl -fsSL https://get.docker.com | sh
fi
systemctl enable --now docker

if command -v nvidia-smi >/dev/null 2>&1; then
    echo "==> NVIDIA GPU detected; checking NVIDIA Container Toolkit..."
    if ! command -v nvidia-ctk >/dev/null 2>&1; then
        echo "Warning: nvidia-ctk not found. Install nvidia-container-toolkit for GPU container support."
    fi
fi

mkdir -p "${DATA_DIR}"

if [[ -n "${RELEASE_URL}" ]]; then
    download_agent "${RELEASE_URL}" "${RELEASE_SHA256}"
elif [[ -n "${SCRIPT_PATH}" && -f "${SCRIPT_PATH}" && -x "$(dirname "${SCRIPT_PATH}")/build/rueckgrat-agent" ]]; then
    echo "==> Installing locally built rueckgrat-agent..."
    install -m 0755 "$(dirname "${SCRIPT_PATH}")/build/rueckgrat-agent" "${AGENT_BIN}"
else
    download_release_agent
fi

echo "==> Installing systemd unit..."
cat <<UNIT > "${SERVICE_FILE}"
[Unit]
Description=Rueckgrat Node Agent
After=network-online.target docker.service
Wants=network-online.target

[Service]
Type=simple
ExecStart=${AGENT_BIN} --data-dir ${DATA_DIR} --port ${AGENT_PORT}
Restart=always
RestartSec=3
LimitNOFILE=65536

[Install]
WantedBy=multi-user.target
UNIT

systemctl daemon-reload
systemctl enable rueckgrat-agent
systemctl restart rueckgrat-agent

HOST_IP="$(hostname -I | awk '{print $1}')"
echo ""
echo "Ready — open https://${HOST_IP}:${AGENT_PORT} in your browser."
