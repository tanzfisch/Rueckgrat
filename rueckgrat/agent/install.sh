#!/usr/bin/env bash
set -euo pipefail

AGENT_BIN="/usr/local/bin/rueckgrat-agent"
DATA_DIR="/var/lib/rueckgrat-agent"
SERVICE_FILE="/etc/systemd/system/rueckgrat-agent.service"
AGENT_PORT="${RUECKGRAT_AGENT_PORT:-8443}"
RELEASE_URL="${RUECKGRAT_AGENT_URL:-}"
RELEASE_SHA256="${RUECKGRAT_AGENT_SHA256:-}"

if [[ "$(id -u)" -ne 0 ]]; then
    echo "Please run as root (e.g. sudo ./install.sh)" >&2
    exit 1
fi

echo "==> Checking Docker..."
if ! command -v docker >/dev/null 2>&1; then
    echo "Installing Docker..."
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
    echo "==> Downloading rueckgrat-agent from ${RELEASE_URL}..."
    TMP_BIN="$(mktemp)"
    curl -fsSL "${RELEASE_URL}" -o "${TMP_BIN}"
    if [[ -n "${RELEASE_SHA256}" ]]; then
        echo "${RELEASE_SHA256}  ${TMP_BIN}" | sha256sum -c -
    fi
    install -m 0755 "${TMP_BIN}" "${AGENT_BIN}"
    rm -f "${TMP_BIN}"
elif [[ -x "$(dirname "$0")/build/rueckgrat-agent" ]]; then
    echo "==> Installing locally built rueckgrat-agent..."
    install -m 0755 "$(dirname "$0")/build/rueckgrat-agent" "${AGENT_BIN}"
else
    echo "No RUECKGRAT_AGENT_URL specified and no local build/rueckgrat-agent found." >&2
    exit 1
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
