#!/bin/bash
# ===============================================
# Rueckgrat dev up
# Reads infrastructure.json, stops and starts this host's containers.
# Usage: ./dev.sh [-c FILE] [-v] [-f] [--plain]
# ===============================================

set -euo pipefail

dev_usage() {
    echo "Usage: $0 [-c FILE] [-v] [-f] [--plain] [-h]"
    echo "  -c FILE   infrastructure.json (default: rueckgrat/config/infrastructure.json)"
    echo "  -v        verbose compose"
    echo "  -f        fresh: --no-cache build and remove all rueckgrat containers and volumes"
    echo "  --plain   plain output instead of the gum style"
}

find_local_host_config() {
    local ip host_config=""
    for ip in $HOST_ADDR $(hostname -I 2>/dev/null || true); do
        host_config=$(jq -c --arg addr "$ip" '.hosts[] | select(.addr == $addr)' "$CONFIG_FILE")
        if [[ -n "$host_config" ]]; then
            HOST_ADDR="$ip"
            echo "$host_config"
            return 0
        fi
    done
    return 1
}

stop() {
    echo "🛑 Stopping all Rückgrat containers..."
    docker ps -q --filter "name=rueckgrat_" | xargs -r docker stop
}

STOP_ONLY=false
PLAIN=false

while [[ $# -gt 0 ]]; do
    case $1 in
        -c|--config)
            [[ -n "${2:-}" ]] || { echo "❌ Error: -c requires a file"; exit 1; }
            CONFIG_FILE="$2"
            shift 2
            ;;
        -v|--verbose) VERBOSE=true; DOCKER_PROGRESS_MODE="auto"; shift ;;
        -f|--fresh) CLEAN_BUILD=true; NO_CACHE="--no-cache"; shift ;;
        -h|--help) dev_usage; exit 0 ;;
        -s|--stop) STOP_ONLY=true; shift ;;
        --plain) PLAIN=true; shift ;;
        *) echo "Unknown option: $1"; dev_usage; exit 1 ;;
    esac
done

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"
source "$SCRIPT_DIR/install.sh"

CONFIG_FILE=""
VERBOSE=false
DOCKER_PROGRESS_MODE="quiet"
CLEAN_BUILD=false
NO_CACHE=""
YES=true
KEY_FILE=""
CERT_FILE=""
WORKING_DIR="$SCRIPT_DIR"

export DOCKER_BUILDKIT=1
export COMPOSE_DOCKER_CLI_BUILD=1

ui_init

if $STOP_ONLY; then stop; exit 0; fi

get_info
detect_gpu_backend

[[ -n "$CONFIG_FILE" ]] || CONFIG_FILE="$WORKING_DIR/rueckgrat/config/infrastructure.json"
[[ -f "$CONFIG_FILE" ]] || { echo "❌ Error: config not found: $CONFIG_FILE"; exit 1; }
jq . "$CONFIG_FILE" >/dev/null 2>&1 || { echo "❌ Error: invalid JSON: $CONFIG_FILE"; exit 1; }

host_config="$(find_local_host_config)" || {
    echo "❌ Error: no host in $CONFIG_FILE matches this machine ($HOST_ADDR / $(hostname -I))"
    exit 1
}

REGISTRY_JSON="$(pwd)/rueckgrat/node/data/registry.json"
parse_host_config "$host_config"
print_header "🔧 Rückgrat Dev"
format_host $HOST_ADDR

stop

if $CLEAN_BUILD; then
    volume_cleanup
    docker builder prune -af >/dev/null
fi

if $INSTALL_HUB; then
    deploy_hub
fi

if $INSTALL_NODE; then
    deploy_node
    install_models
    if $INSTALL_LLAMA; then
        [[ -n "$INSTALL_LLAMA_MODEL" ]] || { echo "❌ Error: llama-server has no model in config"; exit 1; }
        deploy_llama "$INSTALL_LLAMA_MODEL"
    fi
    if $INSTALL_INSTRUCT; then
        deploy_instruct "$INSTALL_INSTRUCT_MODEL"
    fi
fi

if [[ -n "$GUM" ]]; then
    echo ""
    ui_banner "Dev up done." "" "following logs (Ctrl-C leaves containers running)..."
else
    print_section
    echo "Dev up done."

    print_section
    echo "Following logs (Ctrl-C leaves containers running)..."
fi
pushd "$WORKING_DIR/rueckgrat" >/dev/null
docker compose logs -f --tail=0
popd >/dev/null