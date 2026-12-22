#!/usr/bin/env bash
# Uninstalls rueckgrat-agent and the Rückgrat stack it deployed on this machine.
# Data volumes (Hub DB, Caddy certs, files, contact backups) and downloaded models are kept
# unless --purge-volumes / --purge-models / --purge-all is given.
set -euo pipefail

AGENT_BIN="/usr/local/bin/rueckgrat-agent"
SERVICE_NAME="rueckgrat-agent"
SERVICE_FILE="/etc/systemd/system/rueckgrat-agent.service"
DATA_DIR="${RUECKGRAT_AGENT_DATA_DIR:-/var/lib/rueckgrat-agent}"
DEFAULT_MODELS_DIR="/var/lib/Rueckgrat/models"
SANDBOX_LABEL="rueckgrat.contact_files"
SANDBOX_IMAGE="rueckgrat-sandbox:latest"

is_true() {
    case "${1,,}" in
        1|true|yes|on) return 0 ;;
        *) return 1 ;;
    esac
}

PURGE_VOLUMES=false
PURGE_MODELS=false
DRY_RUN=false
is_true "${RUECKGRAT_PURGE_VOLUMES:-}" && PURGE_VOLUMES=true
is_true "${RUECKGRAT_PURGE_MODELS:-}" && PURGE_MODELS=true
is_true "${RUECKGRAT_DRY_RUN:-}" && DRY_RUN=true
if is_true "${RUECKGRAT_PURGE_ALL:-}"; then
    PURGE_VOLUMES=true
    PURGE_MODELS=true
fi

usage() {
    cat <<USAGE
Usage: uninstall.sh [--purge-volumes] [--purge-models] [--purge-all] [--dry-run] [-h|--help]

Removes the rueckgrat-agent systemd service, its binary (${AGENT_BIN}), its data
directory (${DATA_DIR}) and the Rückgrat containers it deployed.

By default the data volumes (Hub DB, Caddy certs, files, contact backups) and the
downloaded models are kept.

Options (environment variables for piped use in brackets):
  --purge-volumes   also remove the stack's Docker volumes, its locally built images,
                    the contact backup volumes and ${SANDBOX_IMAGE}   [RUECKGRAT_PURGE_VOLUMES=true]
  --purge-models    also remove the downloaded models (HOST_MODELS_DIR, default
                    ${DEFAULT_MODELS_DIR})                                [RUECKGRAT_PURGE_MODELS=true]
  --purge-all       --purge-volumes and --purge-models                    [RUECKGRAT_PURGE_ALL=true]
  --dry-run         only show what would be done, change nothing          [RUECKGRAT_DRY_RUN=true]
  -h, --help        show this help

RUECKGRAT_AGENT_DATA_DIR=<dir> sets the agent data directory (default /var/lib/rueckgrat-agent).
USAGE
}

for arg in "$@"; do
    case "${arg}" in
        --purge-volumes) PURGE_VOLUMES=true ;;
        --purge-models) PURGE_MODELS=true ;;
        --purge-all) PURGE_VOLUMES=true; PURGE_MODELS=true ;;
        --dry-run) DRY_RUN=true ;;
        -h|--help) usage; exit 0 ;;
        *)
            echo "Unknown option: ${arg}" >&2
            usage >&2
            exit 1
            ;;
    esac
done

if [[ "${DRY_RUN}" != true && "$(id -u)" -ne 0 ]]; then
    echo "Please run as root (e.g. sudo ./uninstall.sh)" >&2
    exit 1
fi

[[ "${DATA_DIR}" != / ]] && DATA_DIR="${DATA_DIR%/}"
STACK_DIR="${DATA_DIR}/stack"

REMOVED=()
KEPT=()
WARNINGS=()

run() {
    if [[ "${DRY_RUN}" == true ]]; then
        echo "   [dry-run] $*"
    else
        "$@"
    fi
}

# ---------------------------------------------------------------- models dir
MODELS_DIR="${DEFAULT_MODELS_DIR}"
if [[ -r "${STACK_DIR}/.env" ]]; then
    env_models="$(sed -n 's/^HOST_MODELS_DIR=//p' "${STACK_DIR}/.env" | tail -n1)"
    env_models="${env_models%\"}"; env_models="${env_models#\"}"
    env_models="${env_models%\'}"; env_models="${env_models#\'}"
    [[ -n "${env_models}" ]] && MODELS_DIR="${env_models}"
elif [[ -e "${STACK_DIR}/.env" ]]; then
    WARNINGS+=("Could not read ${STACK_DIR}/.env (run as root to read it); assuming models in ${DEFAULT_MODELS_DIR}.")
fi
[[ "${MODELS_DIR}" != / ]] && MODELS_DIR="${MODELS_DIR%/}"

# prints why a models directory must not be deleted, or nothing when it is safe
models_dir_refusal() {
    local dir="$1" d resolved
    if [[ "${dir}" != /* ]]; then
        echo "it is not an absolute path"; return 0
    fi
    if [[ "/${dir}/" == *"/../"* || "/${dir}/" == *"/./"* ]]; then
        echo "it contains . or .."; return 0
    fi
    resolved="$(realpath -m -- "${dir}" 2>/dev/null || echo "${dir}")"
    for d in "${dir}" "${resolved}"; do
        d="${d%/}"
        case "${d}" in
            ""|/|/home|/root|/var|/var/lib|/opt)
                echo "'${dir}' is a system or home folder"; return 0 ;;
            /home/*)
                [[ "${d#/home/}" != */* ]] && { echo "'${d}' is a home folder"; return 0; } ;;
            /usr*|/etc*|/bin*|/sbin*|/lib*|/boot*|/dev*|/proc*|/sys*)
                echo "'${d}' is inside a system folder"; return 0 ;;
        esac
        if [[ ! "${d}" =~ ^/[^/]+/.+ ]]; then
            echo "'${d}' is too close to /"; return 0
        fi
    done
    return 1
}

# the data dir is removed as a whole: never a system folder, and at least two segments deep
data_dir_refusal() {
    local d="${DATA_DIR}"
    if [[ "${d}" != /* || "/${d}/" == *"/../"* || "/${d}/" == *"/./"* ]]; then
        echo "it must be an absolute path without . or .."; return 0
    fi
    d="$(realpath -m -- "${d}" 2>/dev/null || echo "${d}")"
    case "${d}" in
        /|/home|/root|/var|/var/lib|/opt|/usr*|/etc*|/bin*|/sbin*|/lib*|/boot*|/dev*|/proc*|/sys*)
            echo "'${d}' is a system folder"; return 0 ;;
    esac
    if [[ ! "${d}" =~ ^/[^/]+/.+ ]]; then
        echo "'${d}' is too close to /"; return 0
    fi
    return 1
}

if refusal="$(data_dir_refusal)"; [[ -n "${refusal}" ]]; then
    echo "Refusing to use the agent data directory '${DATA_DIR}': ${refusal}. Nothing was changed." >&2
    exit 1
fi

if [[ "${PURGE_MODELS}" == true ]]; then
    refusal="$(models_dir_refusal "${MODELS_DIR}" || true)"
    if [[ -n "${refusal}" ]]; then
        echo "Refusing to delete the models directory '${MODELS_DIR}': ${refusal}. Nothing was changed." >&2
        exit 1
    fi
fi

[[ "${DRY_RUN}" == true ]] && echo "==> Dry run: nothing will be changed."

# ---------------------------------------------------------------- systemd
service_present=false
if [[ -e "${SERVICE_FILE}" ]]; then
    service_present=true
elif command -v systemctl >/dev/null 2>&1 && systemctl cat "${SERVICE_NAME}.service" >/dev/null 2>&1; then
    service_present=true
fi
if [[ "${service_present}" == true ]]; then
    echo "==> Stopping and disabling ${SERVICE_NAME}..."
    if command -v systemctl >/dev/null 2>&1; then
        run systemctl stop "${SERVICE_NAME}" || true
        run systemctl disable "${SERVICE_NAME}" || true
    fi
    if [[ -e "${SERVICE_FILE}" ]]; then
        run rm -f "${SERVICE_FILE}"
    fi
    if command -v systemctl >/dev/null 2>&1; then
        run systemctl daemon-reload || true
    fi
    REMOVED+=("systemd service ${SERVICE_NAME}")
else
    echo "==> systemd service ${SERVICE_NAME} not found, skipping."
fi

# ---------------------------------------------------------------- docker
HAVE_DOCKER=false
if command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1; then
    HAVE_DOCKER=true
fi

if [[ "${HAVE_DOCKER}" == true ]] && docker compose version >/dev/null 2>&1; then
    COMPOSE_FILE=""
    for dir in "${STACK_DIR}"; do
        if [[ -f "${dir}/compose.yml" ]]; then COMPOSE_FILE="${dir}/compose.yml"; break; fi
    done
    if [[ -n "${COMPOSE_FILE}" ]]; then
        echo "==> Stopping and removing the Rückgrat stack..."
        down_args=(docker compose -f "${COMPOSE_FILE}" down --remove-orphans)
        if [[ "${PURGE_VOLUMES}" == true ]]; then
            down_args+=(-v --rmi local)
        fi
        run "${down_args[@]}" || WARNINGS+=("docker compose down reported an error.")
        REMOVED+=("Rückgrat stack containers")
        [[ "${PURGE_VOLUMES}" == true ]] && REMOVED+=("stack Docker volumes and locally built images")
    else
        # no compose file: find the containers by the compose working dir label
        leftovers="$(docker ps -aq --filter "label=com.docker.compose.project.working_dir=${STACK_DIR}")"
        if [[ -n "${leftovers}" ]]; then
            echo "==> Removing leftover Rückgrat stack containers..."
            # shellcheck disable=SC2086
            run docker rm -f ${leftovers} || WARNINGS+=("Could not remove all stack containers.")
            REMOVED+=("leftover Rückgrat stack containers")
        fi
        if [[ "${PURGE_VOLUMES}" == true ]]; then
            project="$(basename "${STACK_DIR}")"
            vols="$(docker volume ls -q --filter "label=com.docker.compose.project=${project}")"
            if [[ -n "${vols}" ]]; then
                # shellcheck disable=SC2086
                run docker volume rm ${vols} || WARNINGS+=("Could not remove all stack volumes.")
                REMOVED+=("stack Docker volumes")
            fi
        fi
    fi
fi

if [[ "${HAVE_DOCKER}" == true ]]; then
    sandboxes="$(docker ps -aq --filter "label=${SANDBOX_LABEL}")"
    if [[ -n "${sandboxes}" ]]; then
        echo "==> Removing contact file sandbox containers..."
        # shellcheck disable=SC2086
        run docker rm -f ${sandboxes} || WARNINGS+=("Could not remove all sandbox containers.")
        REMOVED+=("contact file sandbox containers")
    fi
    if [[ "${PURGE_VOLUMES}" == true ]]; then
        backups="$(docker volume ls -q --filter "label=${SANDBOX_LABEL}=backup")"
        if [[ -n "${backups}" ]]; then
            # shellcheck disable=SC2086
            run docker volume rm ${backups} || WARNINGS+=("Could not remove all contact backup volumes.")
            REMOVED+=("contact backup volumes")
        fi
        if docker image inspect "${SANDBOX_IMAGE}" >/dev/null 2>&1; then
            run docker rmi "${SANDBOX_IMAGE}" || WARNINGS+=("Image ${SANDBOX_IMAGE} is still in use, it stays.")
            REMOVED+=("image ${SANDBOX_IMAGE}")
        fi
    fi
elif command -v docker >/dev/null 2>&1; then
    WARNINGS+=("Docker is installed but not reachable; Rückgrat containers and volumes were not touched.")
else
    echo "==> Docker not installed, skipping containers."
fi

# ---------------------------------------------------------------- files
if [[ -e "${AGENT_BIN}" || -L "${AGENT_BIN}" ]]; then
    echo "==> Removing ${AGENT_BIN}..."
    run rm -f "${AGENT_BIN}" "${AGENT_BIN}.bak"
    REMOVED+=("${AGENT_BIN}")
fi
if [[ -d "${DATA_DIR}" ]]; then
    echo "==> Removing ${DATA_DIR}..."
    run rm -rf -- "${DATA_DIR}"
    REMOVED+=("${DATA_DIR}")
fi

if [[ "${PURGE_MODELS}" == true ]]; then
    if [[ -d "${MODELS_DIR}" ]]; then
        echo "==> Removing models in ${MODELS_DIR}..."
        run rm -rf -- "${MODELS_DIR}"
        REMOVED+=("models in ${MODELS_DIR}")
    else
        echo "==> Models directory ${MODELS_DIR} not found, skipping."
    fi
else
    KEPT+=("downloaded models in ${MODELS_DIR}")
fi

if [[ "${PURGE_VOLUMES}" != true ]]; then
    KEPT+=("Docker volumes of the stack (Hub DB, Caddy certs, files, ...) and contact backup volumes")
    KEPT+=("Docker images built for the stack")
fi
KEPT+=("Docker itself")

echo ""
if [[ "${DRY_RUN}" == true ]]; then
    echo "Dry run finished. Would remove:"
else
    echo "Uninstall finished. Removed:"
fi
if [[ ${#REMOVED[@]} -eq 0 ]]; then
    echo "  - nothing (rueckgrat-agent was not installed here)"
else
    for item in "${REMOVED[@]}"; do echo "  - ${item}"; done
fi
echo "Kept:"
for item in "${KEPT[@]}"; do echo "  - ${item}"; done
if [[ ${#WARNINGS[@]} -gt 0 ]]; then
    for item in "${WARNINGS[@]}"; do echo "Warning: ${item}"; done
fi
exit 0
