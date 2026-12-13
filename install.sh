#!/bin/bash
# ===============================================
# Rueckgrat Linux Universal Installer
# Supports: Debian/Ubuntu, Fedora/RHEL, Arch, openSUSE, etc.
# ===============================================

set -euo pipefail

trap 'echo "❌ Error: Error on line $LINENO"' ERR

PARAMETERS=$@

# print_header - Print centered bold header with top/bottom lines
# Usage: print_header "Title text"
# Args:
#   $1 - Header text
print_header() {
    local text="$1"
    local width=$(tput cols 2>/dev/null || echo 80)
    printf '\033[36m%*s\033[0m\n' "$width" '' | tr ' ' '_'
    echo ""
    printf '\033[1m%*s\033[0m\n' $(( (width + ${#text}) / 2 )) "$text"
    printf '\033[36m%*s\033[0m\n' "$width" '' | tr ' ' '_'
    echo ""
    print_info_block
}

# print_section - Print section separator line
# Usage: print_section
# No arguments
print_section() {
    local width=$(tput cols 2>/dev/null || echo 80)
    printf '\033[36m%*s\033[0m\n' "$width" '' | tr ' ' '_'
    echo ""
}

print_config_file_hint() {
    echo ""
    echo "💾 Saved config to $CONFIG_FILE"
    echo ""
    echo "💡 you can use this file for a quicker future install ie:"
    echo "   ./install -c my_config.json -y"
}

# read_tty - Read user input from tty, with default and YES-mode support
# Usage: read_tty <prompt> [default]
# Args:
#   $1 - Prompt text
#   $2 - Default value (optional)
#   $3 - yes mode. if true skip question and answer with default
# Returns: User input or default
read_tty() {
    local prompt="$1"
    local default="${2:-}"
    local yes_mode="${3:-false}"
    if [[ "$yes_mode" == true && -n "$default" ]]; then
        REPLY="$default"
        return
    fi
    local var
    read -p "$prompt" -r var </dev/tty
    REPLY="${var:-$default}"
}

# read_setting - read_tty with a default, asks again until the answer matches the pattern
# Usage: read_setting "Prompt" default pattern   (result in REPLY)
read_setting() {
    local prompt="$1" default="$2" pattern="$3"
    while true; do
        read_tty "$prompt [$default]: " "$default" $YES
        [[ "$REPLY" =~ $pattern ]] && return
        echo -e "\e[1A\e[K     ⚠️ please answer like $default"
    done
}

# read_tty_s - like read_tty but with hidden output. used for passwords
# Usage: read_tty_s <prompt> [default]
# Args:
#   $1 - Prompt text
# Returns: User input or default
read_tty_s() {
    local prompt="$1"
    read -s -p "$prompt" -r REPLY </dev/tty
    echo ""
}

# version_ge - true if $1 >= $2 (dotted versions)
version_ge() {
    [ "$(printf '%s\n%s\n' "$1" "$2" | sort -V | head -n1)" = "$2" ]
}

detect_gpu_backend() {
    local vendor=""
    local pci
    pci="$(lspci -nn 2>/dev/null || true)"

    GPU_INFO=$(lspci | grep -E 'VGA|3D|Display' | sed 's/.*: //' | xargs || echo 'None detected')
    NVIDIA_DRIVER=""
    NVIDIA_CUDA=""
    NVIDIA_COMPUTE_CAP=""
    TORCH_CUDA_INDEX=""
    TORCH_ROCM_INDEX=""

    if echo "$pci" | grep -qi '\[10de:' && { [ -e /dev/nvidia0 ] || command -v nvidia-smi >/dev/null; }; then
        vendor="nvidia"
    elif echo "$pci" | grep -qi '\[1002:' && [ -e /dev/kfd ]; then
        vendor="amd"
    elif echo "$pci" | grep -qiE '\[8086:.*(VGA|3D|Display)' && [ -e /dev/dri ]; then
        vendor="intel"
    elif echo "$pci" | grep -qi '\[10de:'; then
        vendor="nvidia"
    elif echo "$pci" | grep -qi '\[1002:'; then
        vendor="amd"
    elif echo "$pci" | grep -qiE '\[8086:.*(VGA|3D|Display)'; then
        vendor="intel"
    else
        vendor="cpu"
    fi

    case "$vendor" in
        nvidia) TORCH_BACKEND=cuda ;;
        amd)    TORCH_BACKEND=rocm ;;
        intel)  TORCH_BACKEND=xpu ;;
        *)      TORCH_BACKEND=cpu; vendor=cpu ;;
    esac

    if [ "$vendor" = "nvidia" ] && command -v nvidia-smi >/dev/null; then
        NVIDIA_DRIVER=$(nvidia-smi --query-gpu=driver_version --format=csv,noheader | head -n1 | xargs)
        NVIDIA_CUDA=$(nvidia-smi | awk -F'CUDA Version: ' '/CUDA Version/ {print $2; exit}' | awk '{print $1}')
        NVIDIA_COMPUTE_CAP=$(nvidia-smi --query-gpu=compute_cap --format=csv,noheader | head -n1 | xargs)
        case "$NVIDIA_CUDA" in
            12.8*|12.9*|13.*) TORCH_CUDA_INDEX=cu128 ;;
            12.6*|12.7*)      TORCH_CUDA_INDEX=cu126 ;;
            12.4*|12.5*)      TORCH_CUDA_INDEX=cu124 ;;
            12.[123]*)        TORCH_CUDA_INDEX=cu121 ;;
            11.*)             TORCH_CUDA_INDEX=cu118 ;;
            *)                TORCH_CUDA_INDEX=cu118 ;;
        esac
    fi

    if [ "$vendor" = "amd" ]; then
        local gfx=""
        # read the gfx target from the kernel driver (amdgpu/kfd), works without ROCm installed.
        # gfx_target_version is decimal major*10000 + minor*100 + stepping, e.g. 120000 = gfx1200, 100300 = gfx1030
        local v
        v=$(awk '/^gfx_target_version/ && $2 > 0 {print $2; exit}' /sys/class/kfd/kfd/topology/nodes/*/properties 2>/dev/null || true)
        if [ -n "$v" ]; then
            gfx=$(printf 'gfx%d%x%x' $((v / 10000)) $((v / 100 % 100)) $((v % 100)))
        elif command -v rocminfo >/dev/null; then
            gfx=$(rocminfo 2>/dev/null | awk '/Name: +gfx/{print $2; exit}')
        fi
        case "$gfx" in
            gfx120*) TORCH_ROCM_INDEX=rocm6.4 ;;
            gfx110*|gfx103*|gfx101*) TORCH_ROCM_INDEX=rocm6.3 ;;
            *) TORCH_ROCM_INDEX=rocm6.3 ;;
        esac
    fi

    GPU_VENDOR="$vendor"

    case "${GPU_VENDOR:-cpu}" in
        nvidia) LLAMA_SERVER_BACKEND=cuda ;;
        amd)    LLAMA_SERVER_BACKEND=rocm ;;
        intel)  LLAMA_SERVER_BACKEND=intel ;;
        *)      LLAMA_SERVER_BACKEND=cpu ;;
    esac
}

# check_llama_server_backend - fail if host cannot run official server-${backend} image
# Usage: check_llama_server_backend [backend]
check_llama_server_backend() {
    local backend="${1:-${LLAMA_SERVER_BACKEND:-cpu}}"
    local image="ghcr.io/ggml-org/llama.cpp:server-${backend}"

    case "$backend" in
        cuda)
            if ! command -v nvidia-smi >/dev/null; then
                echo "❌ Error: $image needs nvidia-smi (NVIDIA driver)"
                exit 1
            fi
            if [ ! -e /dev/nvidia0 ]; then
                echo "❌ Error: $image needs /dev/nvidia0"
                exit 1
            fi
            # official server-cuda is CUDA 12.8 → Linux driver >= 570
            if ! version_ge "${NVIDIA_DRIVER:-0}" "570"; then
                echo "❌ Error: $image needs NVIDIA driver >= 570 (host: ${NVIDIA_DRIVER:-unknown}, CUDA ${NVIDIA_CUDA:-unknown})"
                echo "   GeForce cannot use CUDA forward-compat. Upgrade the driver."
                exit 1
            fi
            if ! version_ge "${NVIDIA_CUDA:-0}" "12.8"; then
                echo "❌ Error: $image needs driver CUDA >= 12.8 (host nvidia-smi: ${NVIDIA_CUDA:-unknown})"
                exit 1
            fi
            if [ -n "${NVIDIA_COMPUTE_CAP:-}" ] && ! version_ge "$NVIDIA_COMPUTE_CAP" "7.5"; then
                echo "❌ Error: $image is not reliable on compute cap $NVIDIA_COMPUTE_CAP (need >= 7.5, Turing+)"
                exit 1
            fi
            ;;
        rocm)
            if [ ! -e /dev/kfd ]; then
                echo "❌ Error: $image needs AMD KFD (/dev/kfd)"
                exit 1
            fi
            ;;
        intel|sycl) # TODO intel was not tested
            if [ ! -e /dev/dri ]; then
                echo "❌ Error: $image needs /dev/dri"
                exit 1
            fi
            ;;
        cpu) ;;
        *)
            echo "❌ Error: unknown LLAMA_SERVER_BACKEND='$backend' (cuda|rocm|intel|cpu)"
            exit 1
            ;;
    esac
}

# get_info - collect some generall information
# Usage: get_info
# No arguments
get_info() {
    HOSTNAME=$(hostname)
    HOST_ADDR=$(hostname -I | awk '{print $1}')

    CPU_INFO=$(lscpu | grep 'Model name' | awk -F: '{print $2}' | xargs || true)    # some ARM lscpu have no 'Model name'
    

    if [[ -f /etc/os-release ]]; then
        . /etc/os-release
        DISTRO=${ID_LIKE:-$ID}
        
    else
        echo "❌ Error: failed to detect distro"
        exit 1
    fi

    RUECKGRAT_VERSION="unknown"
    if command -v git >/dev/null 2>&1; then    
        RUECKGRAT_VERSION=$(git describe --tags --abbrev=0 2>/dev/null) || true
    fi

    detect_gpu_backend
}

# print_info_block - printing info block
# Usage: print_info_block
# No arguments
print_info_block() {
    # remote runs (--local-config) have no git checkout, so no version to show
    if [[ -z "${LOCAL_CONFIG:-}" ]]; then
        echo "Rückgrat ver   ${RUECKGRAT_VERSION:----}"
        echo ""
    fi
    echo "Host           $HOSTNAME"
    echo "IP             $HOST_ADDR"
    echo "OS             $PRETTY_NAME"
    echo "CPU            $CPU_INFO"
    echo "GPU            $GPU_INFO"
    echo "GPU Vendor     $GPU_VENDOR"
    echo "Torch Backend  $TORCH_BACKEND"
    if [ "${GPU_VENDOR:-}" = "nvidia" ]; then
        echo "NVIDIA driver  ${NVIDIA_DRIVER:----}"
        echo "CUDA (driver)  ${NVIDIA_CUDA:----}"
        echo "Torch CUDA     ${TORCH_CUDA_INDEX:----}"
    fi

    if [ "${GPU_VENDOR:-}" = "amd" ]; then
        echo "Torch ROCM     ${TORCH_ROCM_INDEX:----}"
    fi

    echo ""
    echo "Current dir    $(pwd)"
    echo "Launched with  \"$(echo "$PARAMETERS" | sed -E 's/-p [^ ]+/-p ******/g')\""
}

# volume_cleanup - Check for and optionally remove existing Rueckgrat Docker resources
# Usage: volume_cleanup
# No arguments
volume_cleanup() {
    if command -v docker &> /dev/null; then
        ALL_CONTAINERS=$(docker ps -a -q --filter "name=rueckgrat" 2>/dev/null | wc -l) || {
            echo "❌ Error: Failed to query Docker (permission or daemon issue)" >&2
            exit 1
        }
        if [[ $ALL_CONTAINERS -gt 0 ]]; then
            CLEANUP=false
            if ! $YES; then
                print_section
                echo "Found existing Rueckgrat installation."
                echo ""
                echo "🐳 Container"
                echo "$(docker ps -a --filter "name=rueckgrat" --format "{{.Names}}" | sort | tr '\n' ' ')"
                echo ""
                echo "💾 Volumes"
                echo "$(docker volume ls --filter "name=rueckgrat" --format "{{.Name}}" | sort | tr '\n' ' ')"
                echo ""
                echo "📡 Networks"
                echo "$(docker network ls --filter "name=rueckgrat" --format "{{.Name}}" | sort | tr '\n' ' ')"
                echo ""

                read_tty "Keep previous installation (reuse volumes & containers)? (Y/n): " "Y" $YES
                if [[ "$REPLY" =~ ^[Nn]$ ]]; then
                    CLEANUP=true
                fi
            fi

            if $CLEAN_BUILD || $CLEANUP; then
                print_section
                echo "🗑️ Removing previous Rueckgrat installation..."
                docker stop $(docker ps -q --filter "name=rueckgrat") 2>/dev/null || true
                docker rm -f $(docker ps -a -q --filter "name=rueckgrat") 2>/dev/null || true
                docker volume rm $(docker volume ls -q --filter "name=rueckgrat") 2>/dev/null || true                
                echo "✅ Previous installation cleaned up."
            fi
        fi
    else
        install_docker
    fi
}

# package_available - Check if a package is available in distro-specific repos
# Usage: package_available <package>
# Args:
#   $1 - Package name to check
# Returns:
#   0 if available, 1 otherwise
package_available() {
    local package="$1"

    case "$DISTRO" in
        *debian*|*ubuntu*) apt-cache show "$package" >/dev/null 2>&1 ;;
        *fedora*|*rhel*|*centos*|*rocky*|*alma*) dnf list --available "$package" >/dev/null 2>&1 ;;
        *arch*) pacman -Si "$package" >/dev/null 2>&1 ;;
        *suse*|*opensuse*) zypper search --match-exact "$package" >/dev/null 2>&1 ;;
        *) echo "❌ Error: Unsupported distro $DISTRO"; exit 1 ;;
    esac
    return $?
}

# install_pkg - Install packages using distro-specific package manager
# Usage: install_pkg pkg1 [pkg2 ...]
# Args:
#   $@ - Package names to install
install_pkg() {
    case "$DISTRO" in
        *debian*|*ubuntu*) sudo apt update -y && sudo apt install -y "$@" ;;
        *fedora*|*rhel*|*centos*|*rocky*|*alma*) sudo dnf install -y "$@" ;;
        *arch*) sudo pacman -Syu --noconfirm "$@" ;;
        *suse*|*opensuse*) sudo zypper install -y "$@" ;;
        *) echo "❌ Error: Unsupported distro. Install $@ manually."; exit 1 ;;
    esac
}

# lib_installed - true if the shared library (file name, e.g. libmpv.so.2) is known to the dynamic linker
# Usage: lib_installed libmpv.so.2
lib_installed() {
    local libs
    libs="$(ldconfig -p 2>/dev/null || /sbin/ldconfig -p 2>/dev/null || true)"
    [[ "$libs" == *"$1"* ]]
}

# Lookup table: package -> test command
declare -A pkg_check=(
    ["python3.13-venv"]="python3.13 -m venv --help &> /dev/null"
    ["build-essential"]="gcc --version &> /dev/null"
    ["python3.11-dev"]="python3.11-config --help &> /dev/null"    
    ["ninja-build"]="command -v ninja &> /dev/null"
    ["libgtk-3-dev"]="pkg-config --exists gtk+-3.0 &> /dev/null"
    ["libmpv-dev"]="pkg-config --exists mpv &> /dev/null"
    ["libmpv2"]="lib_installed libmpv.so.2"
    ["mpv-libs"]="lib_installed libmpv.so.2"
    ["mpv"]="lib_installed libmpv.so.2"
    ["libgstreamer-plugins-base1.0-0"]="lib_installed libgstapp-1.0.so.0"
    ["gstreamer1-plugins-base"]="lib_installed libgstapp-1.0.so.0"
    ["gst-plugins-base"]="lib_installed libgstapp-1.0.so.0"
    ["gstreamer-plugins-base"]="lib_installed libgstapp-1.0.so.0"
    ["libportaudio2"]="lib_installed libportaudio.so.2"
    ["portaudio"]="lib_installed libportaudio.so.2"
)

# install_dependencies - Check and install missing packages
# Usage: install_dependencies pkg1 [pkg2 ...]
# Args:
#   $@ - List of package names to check/install
install_dependencies() {
    local deps=("$@")
    local missing_deps=()
    for pkg in "${deps[@]}"; do
        check="${pkg_check[$pkg]:-command -v $pkg &> /dev/null}"
        if ! eval "$check"; then
            missing_deps+=("$pkg")
        fi
    done

    if [ ${#missing_deps[@]} -gt 0 ]; then
        print_section
        echo "📦 detected missing dependencies: ${missing_deps[*]}"

        read_tty "Install dependencies? (Y/n): " "Y" $YES
        if [[ $REPLY =~ ^[Yy]$ ]]; then
            install_pkg "${missing_deps[@]}"
            echo "✅ Dependencies installed."
        fi
    fi
}

# install_docker - Install Docker
# Usage: install_docker
# No arguments
install_docker() {
    if ! command -v docker &> /dev/null; then
        print_section
        echo "📦 detected missing docker"

        read_tty "Install docker? (Y/n): " "Y" $YES
        if [[ $REPLY =~ ^[Yy]$ ]]; then
            curl -fsSL https://get.docker.com -o get-docker.sh
            sudo sh get-docker.sh
            rm -f get-docker.sh
            sudo usermod -aG docker "$SUDO_USER"
            echo "✅ Docker installed."
        else
            echo "⚠️ Warning: Aborted by user"
            exit 0
        fi
    fi

    if ! docker buildx version >/dev/null 2>&1; then
        echo "❌ Error: docker buildx not found"
        exit 1
    fi
}

# install_nvidia_toolkit - Host NVIDIA Container Toolkit for Docker
# Usage: install_nvidia_toolkit
# Expects GPU_VENDOR from detect_gpu_backend. No-op unless nvidia.
install_nvidia_toolkit() {
    [ "${GPU_VENDOR:-}" = "nvidia" ] || return 0

    if command -v nvidia-ctk >/dev/null \
        && command -v nvidia-container-cli >/dev/null \
        && nvidia-container-cli info >/dev/null 2>&1 \
        && docker run --rm --gpus all alpine ls /dev/nvidia0 >/dev/null 2>&1; then
            echo "✅ NVIDIA container toolkit already configured"
            return 0
    fi

    if ! command -v nvidia-smi >/dev/null 2>&1; then
        echo "❌ Error: NVIDIA GPU detected but nvidia-smi missing (install the driver first)"
        exit 1
    fi

    print_section
    echo "📦 NVIDIA GPU needs the container toolkit for Docker"

    read_tty "Install nvidia-container-toolkit? (Y/n): " "Y" $YES
    if [[ ! $REPLY =~ ^[Yy]$ ]]; then
        echo "⚠️ Warning: Aborted by user"
        exit 0
    fi

    local keyring=/usr/share/keyrings/nvidia-container-toolkit-keyring.gpg
    local list=/etc/apt/sources.list.d/nvidia-container-toolkit.list
    local tmp
    tmp="$(mktemp -d)"

    curl -fsSL https://nvidia.github.io/libnvidia-container/gpgkey -o "$tmp/key.asc"
    curl -fsSL https://nvidia.github.io/libnvidia-container/stable/deb/nvidia-container-toolkit.list -o "$tmp/list"

    gpg --batch --yes --dearmor -o "$tmp/keyring.gpg" "$tmp/key.asc"
    sed "s#deb https://#deb [signed-by=$keyring] https://#g" "$tmp/list" > "$tmp/list.signed"

    sudo mkdir -p /usr/share/keyrings
    sudo cp "$tmp/keyring.gpg" "$keyring"
    sudo cp "$tmp/list.signed" "$list"
    sudo chmod 644 "$keyring" "$list"
    rm -rf "$tmp"

    sudo apt-get update
    install_dependencies nvidia-container-toolkit
    sudo nvidia-ctk runtime configure --runtime=docker
    sudo systemctl restart docker

    if docker info 2>/dev/null | grep -qiE 'Runtimes:.*nvidia'; then
        echo "✅ NVIDIA container toolkit installed"
    else
        echo "❌ Error: toolkit installed but Docker has no nvidia runtime"
        exit 1
    fi
}

# install_gvisor - gVisor (runsc) as a Docker runtime: the hub runs the contacts' sandbox containers in it
# (HUB_SANDBOX_RUNTIME), so root in a sandbox (sudo) stays away from the host's kernel. from gVisor's apt repository
# (https://gvisor.dev/docs/user_guide/install/), registered with Docker with GVISOR_ARGS (register_gvisor). without it the
# hub runs the sandboxes with runc and says so in its log
# Usage: install_gvisor
# No arguments
install_gvisor() {
    if gvisor_registered; then
        echo "✅ gVisor (runsc) is registered with Docker"
        return 0
    fi
    if command -v runsc &> /dev/null; then
        register_gvisor
        return 0
    fi
    print_section
    echo "📦 the contacts' sandboxes run in gVisor (runsc), it is not installed"
    case "$DISTRO" in
        *debian*|*ubuntu*) ;;
        *) echo "⚠️ Warning: gVisor comes from an apt repository, install it by hand (https://gvisor.dev/docs/user_guide/install/), until then the sandboxes run with runc"
           return 0 ;;
    esac
    read_tty "Install gVisor? (Y/n): " "Y" $YES
    if [[ ! $REPLY =~ ^[Yy]$ ]]; then
        echo "⚠️ Warning: no gVisor, the sandboxes run with runc"
        return 0
    fi

    local keyring=/usr/share/keyrings/gvisor-archive-keyring.gpg
    local list=/etc/apt/sources.list.d/gvisor.list
    local tmp
    tmp="$(mktemp -d)"
    install_pkg ca-certificates curl gnupg
    curl -fsSL https://gvisor.dev/archive.key -o "$tmp/key.asc"
    gpg --batch --yes --dearmor -o "$tmp/keyring.gpg" "$tmp/key.asc"
    echo "deb [arch=$(dpkg --print-architecture) signed-by=$keyring] https://storage.googleapis.com/gvisor/releases release main" > "$tmp/list"
    sudo mkdir -p /usr/share/keyrings
    sudo cp "$tmp/keyring.gpg" "$keyring"
    sudo cp "$tmp/list" "$list"
    sudo chmod 644 "$keyring" "$list"
    rm -rf "$tmp"

    install_pkg runsc
    register_gvisor
}

# the arguments Docker gives runsc: sudo in a sandbox needs its setuid bit, which gVisor ignores without --allow-suid
GVISOR_ARGS="--allow-suid"

# gvisor_registered - Docker has the runsc runtime with GVISOR_ARGS
# Usage: gvisor_registered
# No arguments
gvisor_registered() {
    docker info --format '{{json .Runtimes.runsc}}' 2>/dev/null | grep -q -- "\"$GVISOR_ARGS\""
}

# register_gvisor - (re)registers the installed runsc with Docker with GVISOR_ARGS: "runsc install" writes the runtime
# to /etc/docker/daemon.json (its runtimeArgs replaced, the rest kept), a reload of Docker reads it, running containers
# keep running
# Usage: register_gvisor
# No arguments
register_gvisor() {
    echo "📦 registering gVisor (runsc $GVISOR_ARGS) with Docker"
    sudo runsc install -- $GVISOR_ARGS
    sudo systemctl reload docker || sudo systemctl restart docker
    if gvisor_registered; then
        echo "✅ gVisor registered with Docker"
    else
        echo "⚠️ Warning: Docker has no runsc runtime with $GVISOR_ARGS, the sandboxes run with runc or without sudo"
    fi
}

# safe_rm_rf - Safely remove file/dir, using sudo only if needed
# Usage: safe_rm_rf <path>
# Args:
#   $1 - Path to remove
safe_rm_rf() {
    [[ -z "$1" || ! -e "$1" ]] && return
    echo "🗑️ $1"
    if [[ -w "$1" ]] || [[ -w "$(dirname "$1")" ]]; then
        rm -rf "$1"
    else
        sudo rm -rf "$1"
    fi
}

# setup_repository - Setup or update Rueckgrat git repository
# Usage: setup_repository
# No arguments
setup_repository() {
    install_dependencies git

    print_section

    if [[ -d ".git" ]]; then
        echo "✅ Using existing repo on branch '$(git branch --show-current)'."
        git pull &> /dev/null || true
    elif [[ -d "Rueckgrat-install" ]]; then
        cd Rueckgrat-install
        echo "✅ Using existing repo on branch '$(git branch --show-current)'."
        git pull &> /dev/null || true
    else
        echo "📥 Cloning fresh copy..."
        git clone https://github.com/tanzfisch/Rueckgrat.git Rueckgrat-install
        cd Rueckgrat-install
    fi

    WORKING_DIR=$(pwd)

    write_default_env
}

service_json() {
  local type="$1" name="$2" port="$3"
  shift 3
  local extra=""
  while [ $# -gt 0 ]; do
    extra="${extra},\"$1\":\"$2\""
    shift 2
  done
  echo "{\"type\":\"$type\",\"name\":\"$name\",\"port\":$port$extra}"
}

module_json() {
  local type="$1" name="$2"
  shift 2
  local extra=""
  while [ $# -gt 0 ]; do
    extra="${extra},\"$1\":\"$2\""
    shift 2
  done
  echo "{\"type\":\"$type\",\"name\":\"$name\"$extra}"
}

# validate_ip - validates ip
# Usage: validate_ip 1.1.1.1
validate_ip() {
    local ip="$1"
    if [[ ! $ip =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}$ ]]; then
        echo "❌ Error: invalid IP"
        exit 1
    fi
}

# ===============================================
# LAN discovery - the machines this user can install Rückgrat on (uninstall.sh uses it too)
# ===============================================

readonly LAN_SCAN_MAX_HOSTS=1024    # a bigger subnet is narrowed to the /24 around this machine's address
readonly LAN_SCAN_TIMEOUT=1         # seconds for one port 22 probe
readonly LAN_SCAN_JOBS=64           # probes at the same time
readonly LAN_SSH_TIMEOUT=5          # seconds for the ssh login of one host

# LAN_PROBE_CMD - shell code lan_probe_host runs on a host, prints key=value lines:
#   name, sudo (yes: without password, password: in a sudo group, no), rsync (yes/no), installed (yes/no),
#   running (rueckgrat containers running)
# installed: rueckgrat containers there (docker without sudo password), or the installer's copy in ~/$REMOTE_DIR
read -r -d '' LAN_PROBE_CMD <<'PROBE' || true
echo "name=$(uname -n)"
if sudo -n true 2>/dev/null; then echo sudo=yes
elif id -nG | grep -qwE 'sudo|wheel|admin'; then echo sudo=password
else echo sudo=no; fi
if command -v rsync >/dev/null 2>&1; then echo rsync=yes; else echo rsync=no; fi
n=0 r=0
if command -v docker >/dev/null 2>&1; then
    d=docker; docker info >/dev/null 2>&1 || d="sudo -n docker"
    n=$($d ps -aq --filter label=com.docker.compose.project=rueckgrat 2>/dev/null | wc -l)
    r=$($d ps -q --filter label=com.docker.compose.project=rueckgrat 2>/dev/null | wc -l)
fi
echo "running=$r"
if [ "$n" -gt 0 ] || [ -f "$HOME/$REMOTE_DIR/install.sh" ]; then echo installed=yes; else echo installed=no; fi
PROBE

# lan_subnets - the IPv4 subnets of this machine's LAN interfaces, one per line as <own ip>/<prefix>
# (docker, bridges, vpn and other virtual interfaces are skipped)
lan_subnets() {
    command -v ip >/dev/null 2>&1 || return 0
    ip -o -4 addr show scope global 2>/dev/null | awk '
        $2 ~ /^(docker|br-|veth|virbr|cni|flannel|podman|lxc|lxd|vmnet|vboxnet|tun|tap|wg|tailscale|zt)/ { next }
        { print $4 }' | sort -u
}

ip_to_int() {
    local a b c d
    IFS=. read -r a b c d <<< "$1"
    echo $(( ((a * 256 + b) * 256 + c) * 256 + d ))
}

int_to_ip() {
    echo "$(( ($1 >> 24) & 255 )).$(( ($1 >> 16) & 255 )).$(( ($1 >> 8) & 255 )).$(( $1 & 255 ))"
}

# lan_subnet_range - network/prefix that gets scanned for a subnet (narrowed to a /24 if it is too big)
# Usage: lan_subnet_range 192.168.2.39/24   -> 192.168.2.0/24
lan_subnet_range() {
    local addr="${1%/*}" prefix="${1#*/}" size
    (( 2 ** (32 - prefix) > LAN_SCAN_MAX_HOSTS )) && prefix=24
    size=$(( 2 ** (32 - prefix) ))
    echo "$(int_to_ip $(( $(ip_to_int "$addr") & ~(size - 1) & 0xFFFFFFFF )))/$prefix"
}

# lan_subnet_hosts - every host address of lan_subnet_range, one per line (no network and broadcast address)
# Usage: lan_subnet_hosts 192.168.2.39/24
lan_subnet_hosts() {
    local range prefix base size n
    range=$(lan_subnet_range "$1")
    prefix="${range#*/}"
    (( prefix >= 31 )) && return 0
    size=$(( 2 ** (32 - prefix) ))
    base=$(ip_to_int "${range%/*}")
    for (( n = base + 1; n < base + size - 1; n++ )); do
        int_to_ip "$n"
    done
}

# lan_ssh_hosts - the addresses in the subnets with an open ssh port, sorted, one per line.
# nmap if it is installed, otherwise parallel bash /dev/tcp probes
# Usage: lan_ssh_hosts <subnet>...
lan_ssh_hosts() {
    local subnet
    for subnet in "$@"; do
        if command -v nmap >/dev/null 2>&1; then
            { nmap -n -Pn -sT -p 22 --open -T4 --max-retries 1 --host-timeout 5s -oG - "$(lan_subnet_range "$subnet")" 2>/dev/null || true; } |
                awk '/22\/open/ { print $2 }'
        else
            # shellcheck disable=SC2016 # $1 is expanded by the probing bash
            { lan_subnet_hosts "$subnet" | xargs -r -P "$LAN_SCAN_JOBS" -I{} \
                timeout "$LAN_SCAN_TIMEOUT" bash -c 'exec 3<>"/dev/tcp/$1/22" && echo "$1"' _ {} 2>/dev/null || true; }
        fi
    done | sort -u -t. -k1,1n -k2,2n -k3,3n -k4,4n
}

# lan_probe_host - LAN_PROBE_CMD on one host without asking anything: ssh key login as SUDO_USER (BatchMode).
# this machine directly when it needs no ssh (lan_discover). new host keys go to a throwaway file, so nothing
# is pinned in ~/.ssh/known_hosts before you pick the host; a changed key still fails
# Usage: lan_probe_host <addr> <throwaway known_hosts file> <direct: true|false>
lan_probe_host() {
    local addr="$1" known="$2" direct="$3"
    if $direct && is_local_host "$addr"; then
        sh -s <<< "REMOTE_DIR=$REMOTE_DIR; $LAN_PROBE_CMD" 2>/dev/null
        return
    fi
    timeout $(( LAN_SSH_TIMEOUT * 3 )) ssh -o BatchMode=yes -o ConnectTimeout="$LAN_SSH_TIMEOUT" -o User="$SUDO_USER" \
        -o StrictHostKeyChecking=accept-new -o UserKnownHostsFile="$known $HOME/.ssh/known_hosts" \
        "$addr" sh -s <<< "REMOTE_DIR=$REMOTE_DIR; $LAN_PROBE_CMD" 2>/dev/null
}

# lan_unusable - why a probed host can't be used, empty if it can
# install: sudo (password is fine, sudo_prepare asks once) and rsync (sync_host), uninstall: sudo and Rückgrat there
# Usage: lan_unusable install|uninstall <sudo> <rsync> <installed> <direct>
lan_unusable() {
    local mode="$1" sudo="$2" rsync="$3" installed="$4" direct="$5"
    [[ "$sudo" == no ]] && { echo "no sudo rights"; return; }
    if [[ "$mode" == install ]]; then
        [[ "$rsync" == yes ]] || $direct || echo "rsync missing"
    else
        [[ "$installed" == yes ]] || echo "no Rückgrat"
    fi
    return 0
}

# lan_discover - find the machines on the LAN this user can log in to with the ssh key and use for install or
# uninstall. fills LAN_ADDRS, LAN_NAMES, LAN_SUDO, LAN_INSTALLED, LAN_CONTAINERS_RUNNING (same index). quick and quiet: no prompts,
# hosts without a key login are left out, the others that can't be used are listed with the reason.
# this machine: install --in-place and uninstall need no ssh to it, so it is checked directly
# Usage: lan_discover install|uninstall
lan_discover() {
    local mode="$1" direct=false subnets=() addrs=() addr tmp i=0 k v reason
    local -A info
    LAN_ADDRS=() LAN_NAMES=() LAN_SUDO=() LAN_INSTALLED=() LAN_CONTAINERS_RUNNING=()
    [[ "$mode" == uninstall ]] || $IN_PLACE && direct=true

    mapfile -t subnets < <(lan_subnets)
    if (( ${#subnets[@]} )); then
        echo "🔎 Searching ${subnets[*]} for machines with ssh..."
        mapfile -t addrs < <(lan_ssh_hosts "${subnets[@]}")
    fi
    if $direct && [[ -n "${HOST_ADDR:-}" && " ${addrs[*]} " != *" $HOST_ADDR "* ]]; then
        addrs=("$HOST_ADDR" "${addrs[@]}")
    fi
    if (( ${#addrs[@]} == 0 )); then
        echo "   no machine with ssh found"
        return 0
    fi

    echo "🔑 Checking login and sudo for $SUDO_USER on ${#addrs[@]} machine(s)..."
    tmp=$(mktemp -d)
    for addr in "${addrs[@]}"; do
        lan_probe_host "$addr" "$tmp/known_hosts" "$direct" > "$tmp/host-$addr" &
        (( ++i % LAN_SCAN_JOBS == 0 )) && wait
    done
    wait

    for addr in "${addrs[@]}"; do
        info=()
        while IFS='=' read -r k v; do
            [[ -n "$k" ]] && info[$k]="$v"
        done < "$tmp/host-$addr"
        [[ -n "${info[name]:-}" ]] || continue
        reason=$(lan_unusable "$mode" "${info[sudo]:-no}" "${info[rsync]:-no}" "${info[installed]:-no}" \
            "$($direct && is_local_host "$addr" && echo true || echo false)")
        if [[ -n "$reason" ]]; then
            echo "   ⏭️ $addr (${info[name]}): $reason"
            continue
        fi
        LAN_ADDRS+=("$addr")
        LAN_NAMES+=("${info[name]}")
        LAN_SUDO+=("${info[sudo]}")
        LAN_INSTALLED+=("${info[installed]:-no}")
        LAN_CONTAINERS_RUNNING+=("${info[running]:-0}")
    done
    rm -rf "$tmp"
}

# lan_host_label - one menu line for a discovered host
# Usage: lan_host_label <index>
lan_host_label() {
    local i="$1" label
    label=$(printf "%-15s %s" "${LAN_ADDRS[i]}" "${LAN_NAMES[i]}")
    is_local_host "${LAN_ADDRS[i]}" && label+=" (this machine)"
    [[ "${LAN_SUDO[i]}" == password ]] && label+="  🔐 sudo asks for the password"
    [[ "${LAN_INSTALLED[i]}" == yes ]] && label+="  ✅ Rückgrat installed (${LAN_CONTAINERS_RUNNING[i]:-0} containers running)"
    echo "$label"
}

# select_target_host - the next install target: a number from the LAN_ADDRS menu or a typed IP, empty = done.
# without discovered hosts it is the plain question
# Usage: select_target_host <address already in the plan>...   (result in REPLY)
select_target_host() {
    local chosen=" $* " i
    if (( ${#LAN_ADDRS[@]} == 0 )); then
        read_tty "Target host (IP/hostname, empty=done): " ""
        return
    fi
    echo "Machines found on the LAN:"
    for i in "${!LAN_ADDRS[@]}"; do
        printf "   %2d) %s%s\n" $(( i + 1 )) "$(lan_host_label "$i")" \
            "$([[ "$chosen" == *" ${LAN_ADDRS[i]} "* ]] && echo "  [selected]")"
    done
    while true; do
        read_tty "Target host (number, or type an IP, empty=done): " ""
        if [[ "$REPLY" =~ ^[0-9]+$ ]]; then
            if (( REPLY < 1 || REPLY > ${#LAN_ADDRS[@]} )); then
                echo "   ⚠️ pick 1-${#LAN_ADDRS[@]}"
                continue
            fi
            REPLY="${LAN_ADDRS[REPLY - 1]}"
        fi
        if [[ -n "$REPLY" && "$chosen" == *" $REPLY "* ]]; then
            echo "   ⚠️ $REPLY is selected already"
            continue
        fi
        return
    done
}

# setup - Interactively collect target hosts + per-host components, then the
# optional Cloudflare node (asked once, after all hosts)
# Supports json config file loading/saving 
# Usage: setup
setup() {
    print_section

    if [[ -n "${CONFIG_FILE:-}" ]]; then
        if jq . "$CONFIG_FILE" >/dev/null 2>&1; then
            echo "📂 found valid config at $CONFIG_FILE"

            mkdir -p "$WORKING_DIR/rueckgrat/config"
            cp -f "$CONFIG_FILE" "$WORKING_DIR/rueckgrat/config/infrastructure.json"
            CONFIG_FILE="$WORKING_DIR/rueckgrat/config/infrastructure.json"

            print_config_file_hint
        else
            echo "❌ Error: Failed to load config from $CONFIG_FILE"
            exit 1
        fi
        return
    fi

    echo "Select hosts and their configuration"

    local hosts_json='[]'
    local host_addr host_json services_json chosen=()

    LAN_ADDRS=()
    $NO_SCAN || lan_discover install

    while true; do
        echo ""
        mapfile -t chosen < <(jq -r '.[].addr' <<< "$hosts_json")
        select_target_host "${chosen[@]}"
        host_addr=$REPLY
        [[ -z "$host_addr" ]] && break

        validate_ip "$host_addr"

        select_components

        host_json=$(jq -n \
            --arg addr "$host_addr" \
            --arg models_dir "$HOST_MODELS_DIR" \
            '{addr: $addr, models_dir: $models_dir}')

        if $INSTALL_NODE; then
            services_json='[]'

            if $INSTALL_LLAMA; then
                services_json=$(jq \
                    --arg port       "$LLAMA_SERVER_PORT" \
                    --arg model      "$INSTALL_LLAMA_MODEL" \
                    --arg ctx        "$LLAMA_SERVER_MAX_CONTEXT" \
                    --arg gpu_layers "$LLAMA_SERVER_GPU_LAYERS" \
                    --arg flash_attn "$LLAMA_SERVER_FLASH_ATTN" \
                    --arg temp       "$LLAMA_SERVER_TEMP" \
                    --arg n_parallel "$LLAMA_SERVER_N_PARALLEL" \
                    --arg extra_args "$LLAMA_SERVER_EXTRA_ARGS" \
                    '. + [{
                        type: "text_to_text",
                        name: "llama_server",
                        port:        ($port       | tonumber),
                        model:       $model,
                        max_context: ($ctx        | tonumber),
                        gpu_layers:  ($gpu_layers | tonumber),
                        flash_attn:  $flash_attn,
                        temp:        ($temp       | tonumber),
                        n_parallel:  ($n_parallel | tonumber),
                        extra_args:  $extra_args
                    }]' <<< "$services_json")
            fi

            if $INSTALL_INSTRUCT; then
                services_json=$(jq \
                    --arg port       "$INSTRUCT_SERVER_PORT" \
                    --arg model      "$INSTALL_INSTRUCT_MODEL" \
                    --arg ctx        "$INSTRUCT_SERVER_MAX_CONTEXT" \
                    --arg gpu_layers "$INSTRUCT_SERVER_GPU_LAYERS" \
                    --arg flash_attn "$INSTRUCT_SERVER_FLASH_ATTN" \
                    --arg temp       "$INSTRUCT_SERVER_TEMP" \
                    --arg n_parallel "$INSTRUCT_SERVER_N_PARALLEL" \
                    --arg extra_args "$INSTRUCT_SERVER_EXTRA_ARGS" \
                    '. + [{
                        type: "text_to_instruct",
                        name: "instruct_server",
                        port:        ($port       | tonumber),
                        model:       $model,
                        max_context: ($ctx        | tonumber),
                        gpu_layers:  ($gpu_layers | tonumber),
                        flash_attn:  $flash_attn,
                        temp:        ($temp       | tonumber),
                        n_parallel:  ($n_parallel | tonumber),
                        extra_args:  $extra_args
                    }]' <<< "$services_json")
            fi

            if $INSTALL_IMAGE_GEN; then
                services_json=$(jq '. + [{type: "text_to_image", name: "image_gen"}]' <<< "$services_json")
            fi

            if $INSTALL_TTS; then
                services_json=$(jq --arg model "$TTS_MODEL" \
                    '. + [{type: "text_to_speech", name: "tts", model: $model}]' <<< "$services_json")
            fi

            if $INSTALL_STT; then
                services_json=$(jq --arg workers "$STT_WORKERS" \
                    '. + [{type: "speech_to_text", name: "stt", workers: ($workers | tonumber)}]' <<< "$services_json")
            fi

            if $INSTALL_EMBEDDING; then
                services_json=$(jq '. + [{type: "text_to_embedding", name: "embedding"}]' <<< "$services_json")
            fi

            if $INSTALL_DECISION; then
                services_json=$(jq '. + [{type: "text_to_decision", name: "decision"}]' <<< "$services_json")
            fi

            if $INSTALL_CAMERAS; then
                services_json=$(jq '. + [{type: "camera_relay", name: "camera_relay"}]' <<< "$services_json")
            fi

            host_json=$(jq \
                --arg port "$NODE_PORT" --arg hf_token "${HF_TOKEN:-}" \
                --argjson services "$services_json" \
                '. + {node: ({port: ($port | tonumber), services: $services}
                             + (if $hf_token == "" then {} else {hf_token: $hf_token} end))}' <<< "$host_json")
        fi

        if $INSTALL_HUB; then
            # hub.secret_key signs the hub's login tokens, saved here like cloudflare.token (empty = not saved)
            host_json=$(jq --arg port "$HUB_PORT" --arg signup_mode "$SIGNUP_MODE" --arg secret_key "$HUB_SECRET_KEY" \
                --arg fetch_allow "${HUB_FETCH_ALLOW:-}" --arg nomad_url "${HUB_NOMAD_URL:-}" \
                --arg file_share "${HUB_FILE_SHARE:-$HUB_FILE_SHARE_DEFAULT}" --arg share_exclude "${HUB_FILE_SHARE_EXCLUDE:-}" \
                --arg smb_port "${HUB_SMB_PORT:-}" \
                --arg m_start "$HUB_MAINTENANCE_START" --arg m_end "$HUB_MAINTENANCE_END" --arg m_batch "$HUB_MAINTENANCE_BATCH" \
                --arg m_interval "$HUB_MAINTENANCE_INTERVAL" --arg m_small "$HUB_MAINTENANCE_SMALL_BATCH" \
                --arg t_max "$HUB_TASKS_MAX" --arg t_interval "$HUB_TASKS_MIN_INTERVAL" \
                '. + {hub: ({port: ($port | tonumber), signup_mode: $signup_mode,
                             maintenance: {start: $m_start, end: $m_end, batch: ($m_batch | tonumber),
                                           interval: ($m_interval | tonumber), small_batch: ($m_small | tonumber)},
                             tasks: {max: ($t_max | tonumber), min_interval: ($t_interval | tonumber)},
                             file_share: ({kind: $file_share}
                                          + (if $share_exclude == "" then {} else {exclude: $share_exclude} end)
                                          + (if $file_share != "smb" or $smb_port == "" then {} else {port: ($smb_port | tonumber)} end))}
                            + (if $secret_key == "" then {} else {secret_key: $secret_key} end)
                            + (if $fetch_allow == "" then {} else {fetch_allow: $fetch_allow} end)
                            + (if $nomad_url == "" then {} else {nomad_url: $nomad_url} end))}' <<< "$host_json")
        fi

        if $INSTALL_CHAT; then
            host_json=$(jq '. + {chat: {}}' <<< "$host_json")
        fi

        if $INSTALL_SURVEILLANCE; then
            host_json=$(jq --arg host "$SURVEILLANCE_HUB_HOST" --arg port "$SURVEILLANCE_HUB_PORT" \
                '. + {surveillance: {hub_host: $host, hub_port: ($port | tonumber)}}' <<< "$host_json")
        fi

        hosts_json=$(jq --argjson host "$host_json" '. + [$host]' <<< "$hosts_json")
    done

    if ! jq -e 'any(.[]; any(.node.services[]?; .type == "text_to_text"))' <<< "$hosts_json" >/dev/null; then
        echo ""
        echo "⚠️ Warning: no host runs llama-server, Rückgrat needs an LLM to answer"
    fi

    local cloudflare_json users_json
    select_cloudflare "$hosts_json"
    cloudflare_json="$CLOUDFLARE_JSON"

    select_default_users
    users_json="$USERS_JSON"

    select_chat_apk

    CONFIG_FILE="$WORKING_DIR/rueckgrat/config/infrastructure.json"
    jq --argjson cloudflare "$cloudflare_json" --argjson users "$users_json" --argjson chat_apk "$CHAT_APK" \
        '{hosts: ., cloudflare: $cloudflare, users: $users, chat_apk: $chat_apk}' <<< "$hosts_json" > "$CONFIG_FILE"
    print_config_file_hint
}

# select_default_users - Ask once whether default users should be created on the hub.
# They're saved in the config, so a reinstall from it recreates them without asking.
# Usage: select_default_users
# Sets: USERS_JSON (the "users" list for the config file), e.g. [{"name":"martin","email":null}]
select_default_users() {
    local name email
    USERS_JSON='[]'

    echo ""
    read_tty "Would you like some default users? (y/N): " "n"
    if ! [[ "$REPLY" =~ ^[Yy]$ ]]; then
        return
    fi

    while true; do
        read_tty "     User name (empty=done): " ""
        name="$REPLY"
        [[ -z "$name" ]] && break
        read_tty "     Email for $name (optional): " ""
        email="$REPLY"
        # empty email -> null in the JSON
        USERS_JSON=$(jq -c --arg name "$name" --arg email "$email" \
            '. + [{name: $name, email: (if $email == "" then null else $email end)}]' <<< "$USERS_JSON")
    done
}

# select_chat_apk - Ask once whether an Android APK of the chat client should be built.
# Saved in the config as "chat_apk", so a reinstall from it (-c) builds it again without asking.
# Usage: select_chat_apk
# Sets: CHAT_APK (true or false)
select_chat_apk() {
    CHAT_APK=false

    echo ""
    read_tty "Would you like to build an Android APK for the chat client? (y/N): " "n"
    [[ "$REPLY" =~ ^[Yy]$ ]] && CHAT_APK=true
    echo -e "\e[1A\e[K [$( [[ $CHAT_APK == true ]] && echo '✅' || echo '⚫' )] Android APK (chat client)"
}

# select_cloudflare - Ask once whether a Cloudflare node (cloudflared) is wanted,
# where it goes and which tunnel token it uses
# Token: asked here and saved in the config (never read from rueckgrat/.env)
# Usage: select_cloudflare '<hosts json>'
# Sets: CLOUDFLARE_JSON (the "cloudflare" block for the config file)
select_cloudflare() {
    local hosts_json="$1"
    local hub_addr hub_port cf_addr token
    CLOUDFLARE_JSON='{"enabled": false}'

    hub_addr=$(jq -r '[.[] | select(.hub)][0].addr // empty' <<< "$hosts_json")
    hub_port=$(jq -r '[.[] | select(.hub)][0].hub.port // empty' <<< "$hosts_json")
    hub_port="${hub_port:-$HUB_PORT_DEFAULT}"

    echo ""
    service_hint " " cloudflare
    read_tty "Would you also like a Cloudflare node (tunnel to the hub)? (y/N): " "n"
    if ! [[ "$REPLY" =~ ^[Yy]$ ]]; then
        echo -e "\e[1A\e[K [⚫] Cloudflare"
        return
    fi
    if [[ -z "$hub_addr" ]]; then
        echo "⚠️ Warning: no hub selected, Cloudflare node skipped"
        return
    fi
    echo -e "\e[1A\e[K [✅] Cloudflare"

    # no default: cloudflared is meant for its own machine, not the hub
    while true; do
        read_tty "Cloudflare node IP: " ""
        [[ -n "$REPLY" ]] && break
        echo -e "\e[1A\e[K     ⚠️ please enter the IP of the Cloudflare node"
    done
    cf_addr="$REPLY"
    validate_ip "$cf_addr"
    echo -e "\e[1A\e[K     IP: $cf_addr"

    read_tty_s "     Cloudflare tunnel token (empty = no tunnel): "
    token="$REPLY"
    if [[ -z "$token" ]]; then
        echo "     no token, no tunnel"
        return
    fi
    # the input is hidden, so confirm that something arrived without showing it
    echo -e "\e[1A\e[K     Cloudflare tunnel token: ******** (${#token} characters)"

    CLOUDFLARE_JSON=$(jq -nc --arg addr "$cf_addr" --arg hub_addr "$hub_addr" --arg hub_port "$hub_port" --arg token "$token" \
        '{enabled: true, addr: $addr, hub_addr: $hub_addr, hub_port: ($hub_port | tonumber), token: $token}')
}

# select_hub_secret - Ask for the key that signs the hub's login tokens (HUB_SECRET_KEY).
# Saved in the hub host's config as "hub.secret_key", so a reinstall from it (-c) keeps
# every device logged in. Enter (or -y) generates one, "none" leaves it unset
# (the hub then falls back to its public default key and logs a warning)
# Usage: select_hub_secret
# Sets: HUB_SECRET_KEY
select_hub_secret() {
    HUB_SECRET_KEY=""
    if [[ "${YES:-false}" != true ]]; then
        while true; do
            read_tty_s "Hub secret key (empty = generate, none = no key): "
            [[ -z "$REPLY" || "$REPLY" == "none" ]] && break
            # .env and sed safe characters only, and long enough to not be guessable
            [[ "$REPLY" =~ ^[A-Za-z0-9._~+/=-]{32,}$ ]] && break
            echo -e "\e[1A\e[K     ⚠️ at least 32 characters of A-Z a-z 0-9 . _ ~ + / = -"
        done
        if [[ "$REPLY" == "none" ]]; then
            echo -e "\e[1A\e[K     Secret key: none (hub uses its public default key)"
            return
        fi
        HUB_SECRET_KEY="$REPLY"
    fi
    if [[ -z "$HUB_SECRET_KEY" ]]; then
        HUB_SECRET_KEY=$(openssl rand -hex 32 2>/dev/null || od -An -tx1 -N32 /dev/urandom | tr -d ' \n')
        echo -e "\e[1A\e[K     Secret key: generated (${#HUB_SECRET_KEY} characters)"
    else
        # the input is hidden, so confirm that something arrived without showing it
        echo -e "\e[1A\e[K     Secret key: ******** (${#HUB_SECRET_KEY} characters)"
    fi
}

# select_nomad - Ask where Project NOMAD runs in the network (optional): its offline library and map are the
# hub's fallbacks without internet. Saved in the hub host's config as "hub.nomad_url" -> NOMAD_URL in .env.
# Changeable later without a reinstall: python -m app.hub_management offline nomad URL (in the hub container)
# Usage: select_nomad
# Sets: HUB_NOMAD_URL ("" = none)
select_nomad() {
    HUB_NOMAD_URL=""
    [[ "${YES:-false}" == true ]] && return 0
    service_hint "     " nomad
    read_tty "NOMAD url (e.g. http://[IP]:8080, empty=none): " ""
    local url="${REPLY// /}"
    if [[ -z "$url" ]]; then
        echo -e "\e[1A\e[K     NOMAD: none"
        return 0
    fi
    [[ "$url" =~ ^https?:// ]] || url="http://$url"
    url=$(sed -E 's#^(https?://[^/]+).*#\1#' <<< "$url")
    HUB_NOMAD_URL="$url"
    if curl -fsS -m 5 "$url/api/health" >/dev/null 2>&1; then
        echo -e "\e[1A\e[K     NOMAD: $url ✅"
    else
        echo -e "\e[1A\e[K     NOMAD: $url (⚠️ not reachable right now, kept anyway)"
    fi
}

# select_file_share - Ask whether and how the hub shares the AI's files as a network drive: none (the default), webdav
# (served by the hub) or smb (the smb service next to it) and, if shared, which file and folder names it leaves out
# (HUB_FILE_SHARE_EXCLUDE_DEFAULT offered). Saved in the hub host's config as "hub.file_share" -> HUB_FILE_SHARE and
# HUB_FILE_SHARE_EXCLUDE in .env. smb: also its port on this machine (HUB_SMB_PORT_DEFAULT offered) -> HUB_SMB_PORT
# Usage: select_file_share
# Sets: HUB_FILE_SHARE (none, webdav or smb), HUB_FILE_SHARE_EXCLUDE (comma separated, "" when none),
#       HUB_SMB_PORT ("" unless smb)
select_file_share() {
    HUB_FILE_SHARE_EXCLUDE=""
    HUB_SMB_PORT=""
    service_hint "     " file_share
    while true; do
        read_tty "Share the AI's files as a network drive, none, webdav or smb? [$HUB_FILE_SHARE_DEFAULT]: " "$HUB_FILE_SHARE_DEFAULT" $YES
        REPLY=$(tr '[:upper:]' '[:lower:]' <<< "$REPLY")
        [[ "$REPLY" == none || "$REPLY" == webdav || "$REPLY" == smb ]] && break
        echo -e "\e[1A\e[K     ⚠️ please answer none, webdav or smb"
    done
    HUB_FILE_SHARE=$REPLY
    echo -e "\e[1A\e[K     Network drive: $HUB_FILE_SHARE"
    [[ "$HUB_FILE_SHARE" != none ]] || return 0
    # .env and sed safe names, no paths, separated by commas
    read_setting "Names not shared (comma separated)?" "$HUB_FILE_SHARE_EXCLUDE_DEFAULT" '^ *[A-Za-z0-9._~+-]+( *, *[A-Za-z0-9._~+-]+)* *,? *$'
    HUB_FILE_SHARE_EXCLUDE=$(sed -E 's/ *, */,/g; s/^ +//; s/[ ,]+$//' <<< "$REPLY")
    echo -e "\e[1A\e[K     Not shared: $HUB_FILE_SHARE_EXCLUDE"
    [[ "$HUB_FILE_SHARE" == smb ]] || return 0
    read_setting "SMB port?" "$HUB_SMB_PORT_DEFAULT" '^([1-9][0-9]{0,3}|[1-5][0-9]{4}|6[0-4][0-9]{3}|65[0-4][0-9]{2}|655[0-2][0-9]|6553[0-5])$'
    HUB_SMB_PORT=$REPLY
    echo -e "\e[1A\e[K     SMB port: $HUB_SMB_PORT"
}

# select_maintenance - the hub's maintenance (conversation summaries): a nightly window with a big batch,
# and small batches during the day. times are each user's local time
# Sets: HUB_MAINTENANCE_START, HUB_MAINTENANCE_END, HUB_MAINTENANCE_BATCH, HUB_MAINTENANCE_INTERVAL, HUB_MAINTENANCE_SMALL_BATCH
select_maintenance() {
    local hhmm='^([01][0-9]|2[0-3]):[0-5][0-9]$' number='^[0-9]+$'
    read_setting "Nightly maintenance from?" "$HUB_MAINTENANCE_START_DEFAULT" "$hhmm"
    HUB_MAINTENANCE_START=$REPLY
    echo -e "\e[1A\e[K     Maintenance from: $HUB_MAINTENANCE_START"
    read_setting "Nightly maintenance until?" "$HUB_MAINTENANCE_END_DEFAULT" "$hhmm"
    HUB_MAINTENANCE_END=$REPLY
    echo -e "\e[1A\e[K     Maintenance until: $HUB_MAINTENANCE_END"
    read_setting "Maintenance items per night?" "$HUB_MAINTENANCE_BATCH_DEFAULT" "$number"
    HUB_MAINTENANCE_BATCH=$REPLY
    echo -e "\e[1A\e[K     Maintenance items per night: $HUB_MAINTENANCE_BATCH"
    read_setting "Maintenance during the day, run every how many minutes (0 = never)?" "$HUB_MAINTENANCE_INTERVAL_DEFAULT" "$number"
    HUB_MAINTENANCE_INTERVAL=$REPLY
    echo -e "\e[1A\e[K     Maintenance during the day every: $HUB_MAINTENANCE_INTERVAL min"
    read_setting "Maintenance items per daytime run?" "$HUB_MAINTENANCE_SMALL_BATCH_DEFAULT" "$number"
    HUB_MAINTENANCE_SMALL_BATCH=$REPLY
    echo -e "\e[1A\e[K     Maintenance items per daytime run: $HUB_MAINTENANCE_SMALL_BATCH"
}

# select_tasks - the limits of the users' tasks (#170, the task tool and the tasks page of the app), per user
# Sets: HUB_TASKS_MAX, HUB_TASKS_MIN_INTERVAL
select_tasks() {
    local number='^[0-9]+$' positive='^[1-9][0-9]*$'
    read_setting "Open tasks per user, at most?" "$HUB_TASKS_MAX_DEFAULT" "$number"
    HUB_TASKS_MAX=$REPLY
    echo -e "\e[1A\e[K     Tasks per user: $HUB_TASKS_MAX"
    read_setting "A task repeats at most every how many minutes?" "$HUB_TASKS_MIN_INTERVAL_DEFAULT" "$positive"
    HUB_TASKS_MIN_INTERVAL=$REPLY
    echo -e "\e[1A\e[K     Tasks repeat at most every: $HUB_TASKS_MIN_INTERVAL min"
}

# service_hint - One or two short lines before a component's question
# Usage: service_hint <indent> <key>   (chat, hub, node, llm, image, tts, stt, embedding, decision, cloudflare, nomad, file_share)
SERVICE_HINTS_SHOWN=" "
service_hint() {
    local indent="$1" key="$2" line lead="💡" lines=()
    [[ "$SERVICE_HINTS_SHOWN" == *" $key "* ]] && return 0
    SERVICE_HINTS_SHOWN+="$key "
    case "$key" in
        chat)       lines=("The Rückgrat chat app: chat, voice and the transcribe app. An Android build is offered at the end of the install.") ;;
        hub)        lines=("Exactly one is required: this is the server the apps log in to.") ;;
        node)       lines=("Runs the AI services. One or more machines can be nodes.") ;;
        llm)        lines=("At least one is required: the LLM writes every reply, plans background jobs and calls the tools. Nothing works without it.") ;;
        instruct)   lines=("A small, fast instruct LLM that improves tool detection next to Laya, and takes over when Laya is not available."
                           "Without: Laya alone, and the main LLM when there is no Laya.") ;;
        hf_token)   lines=("Some models on Hugging Face (gated ones) can only be downloaded with your access token, from huggingface.co/settings/tokens."
                           "Without: only the open models.") ;;
        image)      lines=("Image tools (pictures on request, contact photos), contact profile pictures and the gallery. Without: no image generation.") ;;
        tts)        lines=("Replies read aloud, text into audio files. Without: text only.") ;;
        stt)        lines=("Speak into the chat with the mic, record in the transcribe app. Without: typing only.") ;;
        embedding)  lines=("Long-term memory: contacts remember facts and find them and earlier conversations again. Without: no memories.") ;;
        cameras)    lines=("Finds the IP cameras (ONVIF, mDNS, RTSP) in this machine's network and relays their live streams (go2rtc) through the hub to the surveillance app."
                           "Switches this node to host networking, so the node's container shares this machine's network (needed to find cameras)."
                           "Without: no cameras.") ;;
        surveillance) lines=("A desktop app to scan for cameras and watch them live, a remote view of the hub's camera relay. Needs libmpv for the video."
                           "Runs on its own, the chat client is not needed: it has its own settings and trusts the hub's certificate itself."
                           "Without: no camera view (the relay is not useful on its own).") ;;
        decision)   lines=("Laya spots the tools each message needs, fast and accurate, and filters earlier conversations for memory search."
                           "Without: the LLM has to judge every message, this will be significantly slower.") ;;
        cloudflare) lines=("Reach the hub from outside your network through a Cloudflare tunnel, requires no open ports.") ;;
        file_share) lines=("Mount the AI's files (one folder per contact) as a network drive on your computers, log in with your hub user."
                           "webdav: through the hub's address, also from outside. smb: faster, your computers' own network drive, this network only (port 445 unless changed)."
                           "Without: the files only through the chat.") ;;
        nomad)      lines=("Use project NOMAD if it is available in your network: offline library and map so Web search, Wikipedia and the map keep working without internet."
                           "Without: those need the internet.") ;;
        *)          return 0 ;;
    esac
    for line in "${lines[@]}"; do
        echo "${indent}${lead} $line"
        lead="  "     # a second line goes under the first one's text
    done
}

# select_tts_model - Ask which Chatterbox model the TTS node of this host uses.
# Saved in the host's tts service as "model", so a reinstall from the config (-c) uses it again.
# Configs from before this option have no "model" there -> chatterbox (English)
# Usage: select_tts_model
# Sets: TTS_MODEL (registry name: chatterbox or chatterbox_multilingual)
select_tts_model() {
    TTS_MODEL="chatterbox_multilingual"

    # same index style as the llm selection, 1 (english) is the default
    echo "         1) chatterbox (English only)"
    echo "         2) ⭐ chatterbox_multilingual (23 languages)"
    while true; do
        read_tty "         📋 Select tts model by index [2]: " "2" $YES
        [[ "$REPLY" == "1" || "$REPLY" == "2" ]] && break
        echo -e "\e[1A\e[K         ⚠️ please answer 1 or 2"
    done
    [[ "$REPLY" == "2" ]] && TTS_MODEL="chatterbox_multilingual"
    echo -e "\e[1A\e[K         Model: $TTS_MODEL"
}

# reset_instruct - the optional instruct LLM off, its settings the defaults (select_components, parse_host_config)
reset_instruct() {
    INSTALL_INSTRUCT=false
    INSTALL_INSTRUCT_MODEL="$INSTRUCT_SERVER_MODEL_DEFAULT"
    INSTRUCT_SERVER_PORT="$INSTRUCT_SERVER_PORT_DEFAULT"
    INSTRUCT_SERVER_MODEL=""
    INSTRUCT_SERVER_MAX_CONTEXT="$INSTRUCT_SERVER_MAX_CONTEXT_DEFAULT"
    INSTRUCT_SERVER_GPU_LAYERS="$LLAMA_SERVER_GPU_LAYERS_DEFAULT"
    INSTRUCT_SERVER_FLASH_ATTN="$LLAMA_SERVER_FLASH_ATTN_DEFAULT"
    INSTRUCT_SERVER_TEMP="$INSTRUCT_SERVER_TEMP_DEFAULT"
    INSTRUCT_SERVER_N_PARALLEL="$INSTRUCT_SERVER_N_PARALLEL_DEFAULT"
    INSTRUCT_SERVER_EXTRA_ARGS="$INSTRUCT_SERVER_EXTRA_ARGS_DEFAULT"
}

# select_hf_token - Ask for a Hugging Face access token (optional), for the gated models the node downloads. The input is
# hidden and never printed. Saved in the node's host config as "node.hf_token" (like hub.secret_key) -> HF_TOKEN in .env.
# Empty: not saved, a token already in .env stays
# Usage: select_hf_token
# Sets: HF_TOKEN ("" = none)
select_hf_token() {
    HF_TOKEN=""
    [[ "${YES:-false}" == true ]] && return 0
    service_hint "     " hf_token
    while true; do
        read_tty_s "     Hugging Face token (empty = none, a saved one stays): "
        [[ -z "$REPLY" || "$REPLY" =~ ^[A-Za-z0-9_-]+$ ]] && break     # .env and sed safe characters only
        echo -e "\e[1A\e[K     ⚠️ a token has only A-Z a-z 0-9 _ -"
    done
    HF_TOKEN="$REPLY"
    if [[ -z "$HF_TOKEN" ]]; then
        echo -e "\e[1A\e[K     Hugging Face token: none"
    else
        echo -e "\e[1A\e[K     Hugging Face token: ******** (${#HF_TOKEN} characters)"
    fi
}

# select_components - Prompt user for which components to install
# Usage: select_components
# Sets: INSTALL_CHAT, INSTALL_HUB, INSTALL_NODE, INSTALL_LLAMA
select_components() {
    INSTALL_CHAT=false;
    INSTALL_SURVEILLANCE=false
    SURVEILLANCE_HUB_HOST=""
    SURVEILLANCE_HUB_PORT=""
    INSTALL_HUB=false;
    INSTALL_NODE=false
    INSTALL_LLAMA=false; 
    INSTALL_LLAMA_MODEL=""
    INSTALL_IMAGE_GEN=false
    INSTALL_TTS=false
    TTS_MODEL="chatterbox_multilingual"
    INSTALL_STT=false
    INSTALL_EMBEDDING=false
    INSTALL_DECISION=false
    INSTALL_CAMERAS=false
    reset_instruct
    HF_TOKEN=""
    HUB_SECRET_KEY=""
    HUB_NOMAD_URL=""
    HUB_FILE_SHARE="$HUB_FILE_SHARE_DEFAULT"
    HUB_FILE_SHARE_EXCLUDE=""
    HUB_SMB_PORT=""
    REGISTRY_JSON="${REGISTRY_JSON:-$WORKING_DIR/rueckgrat/node/data/registry.json}"

    echo "Select components:"
    echo ""

    service_hint " " chat
    read_tty "Install native chat client? (Y/n): " "Y"
    [[ "$REPLY" =~ ^[Yy]$ ]] && INSTALL_CHAT=true
    echo -e "\e[1A\e[K [$( [[ $INSTALL_CHAT == true ]] && echo '✅' || echo '⚫' )] Native Chat Client"

    service_hint " " surveillance
    read_tty "Install native surveillance client? (y/N): " "N"
    [[ "$REPLY" =~ ^[Yy]$ ]] && INSTALL_SURVEILLANCE=true
    echo -e "\e[1A\e[K [$( [[ $INSTALL_SURVEILLANCE == true ]] && echo '✅' || echo '⚫' )] Native Surveillance Client"
    if $INSTALL_SURVEILLANCE; then
        read_setting "     Hub host name (or IP address, then $SURVEILLANCE_HUB_HOST_DEFAULT is added to /etc/hosts)" "$SURVEILLANCE_HUB_HOST_DEFAULT" '^[A-Za-z0-9._-]+$'
        SURVEILLANCE_HUB_HOST=$REPLY
        read_setting "     Hub port" "$SURVEILLANCE_HUB_PORT_DEFAULT" '^[0-9]+$'
        SURVEILLANCE_HUB_PORT=$REPLY
    fi

    service_hint " " hub
    read_tty "Install Hub? (Y/n): " "Y"
    [[ "$REPLY" =~ ^[Yy]$ ]] && INSTALL_HUB=true
    echo -e "\e[1A\e[K [$( [[ $INSTALL_HUB == true ]] && echo '✅' || echo '⚫' )] Hub"
    if [[ "$INSTALL_HUB" == true ]]; then
        read_tty "Hub port? [$HUB_PORT_DEFAULT]: " "$HUB_PORT_DEFAULT" $YES
        HUB_PORT=$REPLY
        echo -e "\e[1A\e[K     Port: $HUB_PORT"
        while true; do
            read_tty "Signup mode, open or invite? [$SIGNUP_MODE_DEFAULT]: " "$SIGNUP_MODE_DEFAULT" $YES
            [[ "$REPLY" == "open" || "$REPLY" == "invite" ]] && break
            echo -e "\e[1A\e[K     ⚠️ please answer open or invite"
        done
        SIGNUP_MODE=$REPLY
        echo -e "\e[1A\e[K     Signup: $SIGNUP_MODE"
        select_maintenance
        select_tasks
        select_hub_secret
        select_nomad
        select_file_share
    fi

    service_hint " " node
    read_tty "Install Node? (Y/n): " "Y"
    [[ "$REPLY" =~ ^[Yy]$ ]] && INSTALL_NODE=true
    echo -e "\e[1A\e[K [$( [[ $INSTALL_NODE == true ]] && echo '✅' || echo '⚫' )] Node"
    if $INSTALL_NODE; then
        read_tty "Node port? [$NODE_PORT_DEFAULT]: " "$NODE_PORT_DEFAULT" $YES
        NODE_PORT=$REPLY
        echo -e "\e[1A\e[K     Port: $NODE_PORT"

        service_hint "     " llm
        read_tty "Install llama-server on Node? (Y/n): " "Y"
        [[ "$REPLY" =~ ^[Yy]$ ]] && INSTALL_LLAMA=true
        echo -e "\e[1A\e[K     [$( [[ $INSTALL_LLAMA == true ]] && echo '✅' || echo '⚫' )] llama-server"
        if $INSTALL_LLAMA; then
            read_tty "llama-server port? [$LLAMA_SERVER_PORT_DEFAULT]: " "$LLAMA_SERVER_PORT_DEFAULT" $YES
            LLAMA_SERVER_PORT=$REPLY
            echo -e "\e[1A\e[K         Port: $LLAMA_SERVER_PORT"
            # your model selection code here (multi-line, no overwrite)
            DEFAULT_LLM="cognitivecomputations_Dolphin-Mistral-24B-Venice-Edition-Q6_K_L"            
            TYPE="llm"
            mapfile -t models < <(jq -r --arg t "$TYPE" 'to_entries[] | select(.value.type == $t) | .key' "$REGISTRY_JSON")
            DEFAULT_IDX=0
            for i in "${!models[@]}"; do
                if [[ "${models[i]}" == "$DEFAULT_LLM" ]]; then DEFAULT_IDX=$((i+1)); break; fi
            done
            for i in "${!models[@]}"; do
                if [ "$i" -eq "$((DEFAULT_IDX - 1))" ]; then echo "         $((i+1))) ⭐ ${models[i]}"; else echo "         $((i+1))) ${models[i]}"; fi
            done
            read_tty "         📋 Select model by index [$DEFAULT_IDX]: " "$DEFAULT_IDX"
            idx=$REPLY
            INSTALL_LLAMA_MODEL="${models[idx-1]}"

            eval "$(jq -r --arg k "$INSTALL_LLAMA_MODEL" --arg np "$LLAMA_SERVER_N_PARALLEL_DEFAULT" --arg mc "$LLAMA_SERVER_MAX_CONTEXT_DEFAULT" --arg gl "$LLAMA_SERVER_GPU_LAYERS_DEFAULT" --arg fa "$LLAMA_SERVER_FLASH_ATTN_DEFAULT" --arg tp "$LLAMA_SERVER_TEMP_DEFAULT" '
            .[$k].llama // {} | [
                "LLAMA_SERVER_MAX_CONTEXT=\(.max_context // $mc | @sh)",
                "LLAMA_SERVER_GPU_LAYERS=\(.gpu_layers // $gl | @sh)",
                "LLAMA_SERVER_FLASH_ATTN=\(.flash_attn // $fa | @sh)",
                "LLAMA_SERVER_TEMP=\(.temp // $tp | @sh)",
                "LLAMA_SERVER_N_PARALLEL=\(.n_parallel // $np | @sh)",
                "LLAMA_SERVER_EXTRA_ARGS=\(.extra_args // "" | @sh)"
            ] | join("\n")
            ' "$REGISTRY_JSON")"

            echo -e "         Selected model: $INSTALL_LLAMA_MODEL"
        fi

        service_hint "     " image
        read_tty "Install image generation on Node? (Y/n): " "Y"
        [[ "$REPLY" =~ ^[Yy]$ ]] && INSTALL_IMAGE_GEN=true
        echo -e "\e[1A\e[K     [$( [[ $INSTALL_IMAGE_GEN == true ]] && echo '✅' || echo '⚫' )] ImageGen"

        service_hint "     " tts
        read_tty "Install text to speech (Chatterbox) on Node? (Y/n): " "Y"
        [[ "$REPLY" =~ ^[Yy]$ ]] && INSTALL_TTS=true
        echo -e "\e[1A\e[K     [$( [[ $INSTALL_TTS == true ]] && echo '✅' || echo '⚫' )] TTS"
        if $INSTALL_TTS; then
            select_tts_model
        fi

        service_hint "     " stt
        read_tty "Install speech to text (faster-whisper) on Node? (Y/n): " "Y"
        [[ "$REPLY" =~ ^[Yy]$ ]] && INSTALL_STT=true
        echo -e "\e[1A\e[K     [$( [[ $INSTALL_STT == true ]] && echo '✅' || echo '⚫' )] STT"
        if $INSTALL_STT; then
            read_setting "STT workers (parallel transcriptions)?" "$STT_WORKERS_DEFAULT" '^[1-9][0-9]*$'
            STT_WORKERS=$REPLY
            echo -e "\e[1A\e[K         Workers: $STT_WORKERS"
        fi

        service_hint "     " embedding
        read_tty "Install text embeddings (memory search) on Node? (Y/n): " "Y"
        [[ "$REPLY" =~ ^[Yy]$ ]] && INSTALL_EMBEDDING=true
        echo -e "\e[1A\e[K     [$( [[ $INSTALL_EMBEDDING == true ]] && echo '✅' || echo '⚫' )] Embedding"

        service_hint "     " decision
        read_tty "Install decision model (using Laya) on Node? (Y/n): " "Y"
        [[ "$REPLY" =~ ^[Yy]$ ]] && INSTALL_DECISION=true
        echo -e "\e[1A\e[K     [$( [[ $INSTALL_DECISION == true ]] && echo '✅' || echo '⚫' )] Decision"

        service_hint "     " instruct
        read_tty "Install an optional instruct LLM on Node? (y/N): " "N"
        [[ "$REPLY" =~ ^[Yy]$ ]] && INSTALL_INSTRUCT=true
        echo -e "\e[1A\e[K     [$( [[ $INSTALL_INSTRUCT == true ]] && echo '✅' || echo '⚫' )] Instruct LLM"
        if $INSTALL_INSTRUCT; then
            read_tty "instruct llama-server port? [$INSTRUCT_SERVER_PORT_DEFAULT]: " "$INSTRUCT_SERVER_PORT_DEFAULT" $YES
            INSTRUCT_SERVER_PORT=$REPLY
            echo -e "\e[1A\e[K         Port: $INSTRUCT_SERVER_PORT"
            mapfile -t models < <(jq -r 'to_entries[] | select(.value.type == "llm") | .key' "$REGISTRY_JSON")
            DEFAULT_IDX=0
            for i in "${!models[@]}"; do
                [[ "${models[i]}" == "$INSTRUCT_SERVER_MODEL_DEFAULT" ]] && DEFAULT_IDX=$((i+1))
                if [ "$i" -eq "$((DEFAULT_IDX - 1))" ]; then echo "         $((i+1))) ⭐ ${models[i]}"; else echo "         $((i+1))) ${models[i]}"; fi
            done
            read_tty "         📋 Select model by index [$DEFAULT_IDX]: " "$DEFAULT_IDX"
            INSTALL_INSTRUCT_MODEL="${models[REPLY-1]}"
            echo -e "         Selected model: $INSTALL_INSTRUCT_MODEL"
        fi

        service_hint "     " cameras
        read_tty "Install camera relay on Node? Switches the node to host networking (y/N): " "N"
        [[ "$REPLY" =~ ^[Yy]$ ]] && INSTALL_CAMERAS=true
        echo -e "\e[1A\e[K     [$( [[ $INSTALL_CAMERAS == true ]] && echo '✅' || echo '⚫' )] Camera relay"

        if $INSTALL_LLAMA || $INSTALL_INSTRUCT; then
            select_hf_token
        fi
    fi

    read_tty "Models folder? [$HOST_MODELS_DIR_DEFAULT]: " "$HOST_MODELS_DIR_DEFAULT" $YES
    HOST_MODELS_DIR="$REPLY"
    echo -e "\e[1A\e[K     Models: $HOST_MODELS_DIR"
}

_format_host_jq='
  "\nHost: \($h.addr)",
  "  "+(if $h.chat then "[✅]" else "[⚫]" end)+" Native Chat Client",
  "  "+(if $h.surveillance then "[✅]" else "[⚫]" end)+" Native Surveillance Client",
  "  "+(if $h.hub then "[✅]" else "[⚫]" end)+" Hub"+(if $h.hub.signup_mode then " (signup: \($h.hub.signup_mode))" else "" end)
      +(if $h.hub and (($h.hub.secret_key // "") == "") then " ⚠️ no secret key, default token key" else "" end)
      +(if $h.hub.maintenance then " (maintenance \($h.hub.maintenance.start)-\($h.hub.maintenance.end))" else "" end)
      +({"webdav": " (WebDAV)", "smb": " (SMB)"}[$h.hub.file_share.kind // "none"] // ""),
  "  "+(if $h.node then "[✅]" else "[⚫]" end)+" Node",
  "  "+($h.node.services[]? | "    [✅] \(.name)" + (if .name == "tts" then " (\(.model // "chatterbox"))" else "" end) + (if .workers then " (\(.workers) workers)" else "" end) + (if .type == "camera_relay" then " (host network)" else "" end)),
  "  "+($h.node.modules[]? | "    [✅] \(.name)")
'

format_hosts() {
    if [[ -z "${CONFIG_FILE:-}" ]] || ! jq . "$CONFIG_FILE" >/dev/null 2>&1; then
        echo "❌ Error: Invalid config" >&2
        return 1
    fi

    jq -r ".hosts[] as \$h | $_format_host_jq" "$CONFIG_FILE"
}

format_host() {
    local host="${1:-}"
    if [[ -z "${CONFIG_FILE:-}" ]] || ! jq . "$CONFIG_FILE" >/dev/null 2>&1; then
        echo "❌ Error: Invalid config" >&2
        return 1
    fi

    if [[ -z "$host" ]]; then
        echo "❌ Error: No host specified" >&2
        return 1
    fi

    jq -r --arg host "$host" ".hosts[] | select(.addr == \$host) as \$h | $_format_host_jq" "$CONFIG_FILE"
}

# confirm_install_configuration - Print full multi-host installation plan and ask for final confirmation
# Usage: confirm_install_configuration
# Exits if no components selected or user aborts
confirm_install_configuration() {
    print_section
    echo "Installation plan:"

    format_hosts
    jq -r 'if .cloudflare.enabled == true
           then "\nCloudflare: [✅] cloudflared on \(.cloudflare.addr) -> hub \(.cloudflare.hub_addr):\(.cloudflare.hub_port)"
           else "\nCloudflare: [⚫]" end' "$CONFIG_FILE"
    # configs from before this option have no "chat_apk" key -> false
    jq -r 'if (.chat_apk // false) == true
           then "Android APK: [✅] chat client, built on this machine"
           else "Android APK: [⚫]" end' "$CONFIG_FILE"

    echo ""
    read_tty "Execute this plan? (Y/n): " "Y" $YES
    if ! [[ $REPLY =~ ^[Yy]$ ]]; then
        echo "⚠️ Warning: Aborted by user"
        exit 0
    fi
}

# deploy_hub - Build and start Hub + Caddy containers
# Usage: deploy_hub
# No arguments
deploy_hub() {
    print_section
    echo "🐋 hub & caddy..."

    set_env_value HOST_MODELS_DIR "$HOST_MODELS_DIR"
    set_env_value SIGNUP_MODE "${SIGNUP_MODE:-$SIGNUP_MODE_DEFAULT}"
    set_env_value HUB_PORT "${HUB_PORT:-$HUB_PORT_DEFAULT}"
    # only from the config: no key there -> leave .env alone (a key set by hand stays,
    # otherwise the hub falls back to its default key and warns)
    if [[ -n "${HUB_SECRET_KEY:-}" ]]; then
        set_env_value HUB_SECRET_KEY "$HUB_SECRET_KEY"
    fi
    # optional, only from the config (no prompt): local addresses the hub may fetch, see hub/app/utils/url_check.py.
    # not in the config -> .env is left alone (a value set by hand stays)
    if [[ -n "${HUB_FETCH_ALLOW:-}" ]]; then
        set_env_value HUB_FETCH_ALLOW "$HUB_FETCH_ALLOW"
        echo "   fetch allow  $HUB_FETCH_ALLOW"
    fi
    # optional: where Project NOMAD runs (offline library and map). not in the config -> .env is left alone,
    # the hub management (offline nomad) can set it later
    if [[ -n "${HUB_NOMAD_URL:-}" ]]; then
        set_env_value NOMAD_URL "$HUB_NOMAD_URL"
        echo "   nomad        $HUB_NOMAD_URL"
    fi
    # the file share (none unless the config picks webdav or smb) and the names it leaves out (the default without any
    # in the config). smb: the smb service too, with docker's volumes folder of this machine (the contacts' volumes)
    # and its port here (the default without one in the config)
    local file_share="${HUB_FILE_SHARE:-$HUB_FILE_SHARE_DEFAULT}" services=(hub caddy) profile=() docker_root=""
    set_env_value HUB_FILE_SHARE "$file_share"
    set_env_value HUB_FILE_SHARE_EXCLUDE "${HUB_FILE_SHARE_EXCLUDE:-$HUB_FILE_SHARE_EXCLUDE_DEFAULT}"
    if [[ "$file_share" == smb ]]; then
        services+=(smb)
        profile=(--profile smb)
        set_env_value HUB_SMB_PORT "${HUB_SMB_PORT:-$HUB_SMB_PORT_DEFAULT}"
        docker_root=$(docker info --format '{{.DockerRootDir}}' 2>/dev/null) || docker_root=""
        if [[ -n "$docker_root" ]]; then
            set_env_value HUB_SMB_VOLUMES "$docker_root/volumes"
        fi
    fi
    echo "   file share   $( [[ "$file_share" != none ]] && echo "$file_share (not shared: ${HUB_FILE_SHARE_EXCLUDE:-$HUB_FILE_SHARE_EXCLUDE_DEFAULT})" || echo none )"
    if [[ "$file_share" == smb ]]; then
        echo "   smb port     ${HUB_SMB_PORT:-$HUB_SMB_PORT_DEFAULT}"
    fi

    set_env_value HUB_MAINTENANCE_START "${HUB_MAINTENANCE_START:-$HUB_MAINTENANCE_START_DEFAULT}"
    set_env_value HUB_MAINTENANCE_END "${HUB_MAINTENANCE_END:-$HUB_MAINTENANCE_END_DEFAULT}"
    set_env_value HUB_MAINTENANCE_BATCH "${HUB_MAINTENANCE_BATCH:-$HUB_MAINTENANCE_BATCH_DEFAULT}"
    set_env_value HUB_MAINTENANCE_INTERVAL "${HUB_MAINTENANCE_INTERVAL:-$HUB_MAINTENANCE_INTERVAL_DEFAULT}"
    set_env_value HUB_MAINTENANCE_SMALL_BATCH "${HUB_MAINTENANCE_SMALL_BATCH:-$HUB_MAINTENANCE_SMALL_BATCH_DEFAULT}"
    set_env_value HUB_TASKS_MAX "${HUB_TASKS_MAX:-$HUB_TASKS_MAX_DEFAULT}"
    set_env_value HUB_TASKS_MIN_INTERVAL "${HUB_TASKS_MIN_INTERVAL:-$HUB_TASKS_MIN_INTERVAL_DEFAULT}"

    echo "   signup mode  ${SIGNUP_MODE:-$SIGNUP_MODE_DEFAULT}"
    echo "   maintenance  ${HUB_MAINTENANCE_START:-$HUB_MAINTENANCE_START_DEFAULT}-${HUB_MAINTENANCE_END:-$HUB_MAINTENANCE_END_DEFAULT}" \
         "${HUB_MAINTENANCE_BATCH:-$HUB_MAINTENANCE_BATCH_DEFAULT} items, every ${HUB_MAINTENANCE_INTERVAL:-$HUB_MAINTENANCE_INTERVAL_DEFAULT} min" \
         "${HUB_MAINTENANCE_SMALL_BATCH:-$HUB_MAINTENANCE_SMALL_BATCH_DEFAULT} items"
    echo "   tasks        ${HUB_TASKS_MAX:-$HUB_TASKS_MAX_DEFAULT} per user, repeating at most every ${HUB_TASKS_MIN_INTERVAL:-$HUB_TASKS_MIN_INTERVAL_DEFAULT} min"
    echo "   port         ${HUB_PORT:-$HUB_PORT_DEFAULT}"
    echo "   secret key   $( [[ -n "${HUB_SECRET_KEY:-}" ]] && echo "from config (${#HUB_SECRET_KEY} characters)" || echo "not in config" )"

    # the hub writes its traces into logs/ (compose mounts ../logs). made here as the installing user, otherwise docker
    # makes the missing folder as root and the hub (uid 1000) cannot write into it
    mkdir -p logs
    pushd rueckgrat > /dev/null
    docker compose --profile smb stop hub caddy smb 2>/dev/null || true
    # no smb any more: its container goes
    if [[ "$file_share" != smb ]]; then
        docker compose --profile smb rm -f smb >/dev/null 2>&1 || true
    fi
    # the image of the contacts' sandbox containers and the hub's reader and backup containers (rueckgrat/sandbox): part
    # of the hub, so always built with it (no question). built only, the hub starts its containers itself. before the hub:
    # it needs the image from its start, and makes the sandbox containers of an older image again
    docker compose --profile sandbox build ${DOCKER_QUIET_BUILD:-} ${NO_CACHE:-} sandbox || { echo "❌ Error: Docker compose build of the sandbox image failed."; popd; exit 1; }
    docker compose "${profile[@]}" build ${DOCKER_QUIET_BUILD:-} ${NO_CACHE:-} "${services[@]}" || { echo "❌ Error: Docker compose build of hub & caddy failed."; popd; exit 1; }
    docker compose "${profile[@]}" up -d "${services[@]}" || { echo "❌ Error: Docker compose up of hub & caddy failed."; popd; exit 1; }
    popd > /dev/null

    seed_default_users
}

# seed_default_users - After a fresh (-f) hub deploy the database is empty, so create
# the "users" from the config one by one with hub_management.
# Usage: seed_default_users
seed_default_users() {
    $CLEAN_BUILD || return 0

    # CONFIG_FILE is set by setup and dev.sh; a remote install (--local-config) only has
    # the rsynced copy in the working dir
    local config="${CONFIG_FILE:-$WORKING_DIR/rueckgrat/config/infrastructure.json}"
    [[ -f "$config" ]] || return 0

    local names name i
    mapfile -t names < <(jq -r '.users // [] | .[].name // empty' "$config")
    [[ ${#names[@]} -gt 0 ]] || return 0

    print_section
    echo "👤 default users..."

    # give the freshly started container a moment before docker exec
    for i in $(seq 1 30); do
        docker exec rueckgrat_hub true 2>/dev/null && break
        sleep 1
    done

    for name in "${names[@]}"; do
        docker exec rueckgrat_hub python -m app.hub_management user create "$name" --nsfw --cameras --surveillance \
            || echo "⚠️ Warning: could not create user $name"
    done
}

# gen_caddy_cert - generate caddy certificate
# Usage: gen_caddy_cert
# No arguments
gen_caddy_cert() {
    print_section
    echo "🔑 handling caddy certificate..."
    echo ""
    CADDY_DIR="$WORKING_DIR/rueckgrat/caddy"
    mkdir -p "$CADDY_DIR"

    CADDY_KEY="$CADDY_DIR/rueckgrat-caddy.key"
    CADDY_CERT="$CADDY_DIR/rueckgrat-caddy.cert"

    if [ -n "$KEY_FILE" ] && [ -n "$CERT_FILE" ]; then
        cp $KEY_FILE $CADDY_KEY
        cp $CERT_FILE $CADDY_CERT
        echo "using provided key/cert pair"
    else
        if [ ! -f "$CADDY_KEY" ] || [ ! -f "$CADDY_CERT" ]; then
            openssl req -x509 -nodes -days 365 -newkey rsa:2048 \
            -keyout "$CADDY_KEY" -out "$CADDY_CERT" -subj "/CN=rueckgrat.hub" \
            -addext "subjectAltName = DNS:rueckgrat.hub,DNS:localhost,IP:192.168.2.39"
            echo "generated new key/cert pair"
        else
            echo "use existing key/cert pair"
        fi
    fi
    echo "key: $CADDY_KEY"
    echo "crt: $CADDY_CERT"
}


# check_compose_reset - the camera relay's compose.cameras.yml uses "!reset" (Docker Compose 2.24 or newer)
# Usage: check_compose_reset
# Returns: 1 with an explanation if docker compose is older, or missing
check_compose_reset() {
    local version
    version="$(docker compose version --short 2>/dev/null || true)"
    version="${version#v}"
    version="${version%%[-+]*}"
    if [[ -z "$version" ]] || ! version_ge "$version" "$COMPOSE_RESET_MIN"; then
        echo "❌ Error: the camera relay needs Docker Compose $COMPOSE_RESET_MIN or newer, found: ${version:-none}."
        echo "   Update the docker compose plugin (docker-compose-plugin, or Docker from get.docker.com) and install again."
        return 1
    fi
}

# deploy_node - Build and start Node container
# Usage: deploy_node
# No arguments
deploy_node() {
    print_section
    echo "🐋 node..."

    set_env_value HOST_MODELS_DIR "$HOST_MODELS_DIR"
    set_env_value NODE_PORT "${NODE_PORT:-$NODE_PORT_DEFAULT}"
    set_env_value TTS_MODEL "${TTS_MODEL:-chatterbox}"
    set_env_value STT_WORKERS "${STT_WORKERS:-$STT_WORKERS_DEFAULT}"
    # only from the config: no token there -> leave .env alone (a token set by hand stays). never printed
    if [[ -n "${HF_TOKEN:-}" ]]; then
        set_env_value HF_TOKEN "$HF_TOKEN"
    fi

    BUILD_ARGS=()
    COMPOSE_FILES=(-f compose.yml)

    if [ "$INSTALL_IMAGE_GEN" = true ]; then
        BUILD_ARGS+=(--build-arg INSTALL_IMAGE_GEN=true)
    fi

    if [ "$INSTALL_TTS" = true ]; then
        BUILD_ARGS+=(--build-arg INSTALL_TTS=true)
    fi

    if [ "$INSTALL_STT" = true ]; then
        BUILD_ARGS+=(--build-arg INSTALL_STT=true)
    fi

    if [ "$INSTALL_EMBEDDING" = true ]; then
        BUILD_ARGS+=(--build-arg INSTALL_EMBEDDING=true)
    fi

    if [ "$INSTALL_DECISION" = true ]; then
        BUILD_ARGS+=(--build-arg INSTALL_DECISION=true)
    fi

    # #273 the camera relay: go2rtc in the node, the node on the host network for the discovery multicasts
    if [ "$INSTALL_CAMERAS" = true ]; then
        check_compose_reset || exit 1
        echo "⚠️ Warning: camera relay: the node runs on the host network (its port ${NODE_PORT:-$NODE_PORT_DEFAULT} is this machine's port directly)"
        BUILD_ARGS+=(--build-arg INSTALL_CAMERAS=true)
        COMPOSE_FILES+=(-f compose.cameras.yml)
    fi

    if [[ "$INSTALL_IMAGE_GEN" == true || "$INSTALL_TTS" == true || "$INSTALL_DECISION" == true ]]; then
        BUILD_ARGS+=(--build-arg "TORCH_BACKEND=${TORCH_BACKEND:-cpu}")
        BUILD_ARGS+=(--build-arg "TORCH_CUDA_INDEX=${TORCH_CUDA_INDEX:-cu128}")
        BUILD_ARGS+=(--build-arg "TORCH_ROCM_INDEX=${TORCH_ROCM_INDEX:-rocm6.3}")
    fi

    if [ "$INSTALL_LLAMA" = true ]; then
        BUILD_ARGS+=(--build-arg INSTALL_LLAMA=true)
    fi

    if [ "$INSTALL_INSTRUCT" = true ]; then
        BUILD_ARGS+=(--build-arg INSTALL_INSTRUCT_LLAMA=true)
    fi

    case "${GPU_VENDOR:-cpu}" in
        amd)
            COMPOSE_FILES+=(-f compose.amd.yml)
            HOST_AMD_VIDEO=$(getent group video | cut -d: -f3)
            HOST_AMD_RENDER=$(getent group render | cut -d: -f3)
            [ -n "$HOST_AMD_VIDEO" ] && [ -n "$HOST_AMD_RENDER" ] \
              || { echo "❌ Error: host video/render GIDs not found"; exit 1; }
            export HOST_AMD_VIDEO HOST_AMD_RENDER
            ;;
        nvidia) COMPOSE_FILES+=(-f compose.nvidia.yml) ;;
    esac

    echo "   port        ${NODE_PORT:-$NODE_PORT_DEFAULT}"
    [ "$INSTALL_TTS" = true ] && echo "   tts_model   ${TTS_MODEL:-chatterbox}"
    [ "$INSTALL_STT" = true ] && echo "   stt_workers ${STT_WORKERS:-$STT_WORKERS_DEFAULT}"
    echo "   hf token    $( [[ -n "${HF_TOKEN:-}" ]] && echo "from config (${#HF_TOKEN} characters)" || echo "not in config" )"
    echo "   vendor      ${GPU_VENDOR:-cpu}"
    echo "   backend     ${TORCH_BACKEND:-cpu}"
    echo "   cuda_index  ${TORCH_CUDA_INDEX:-n/a}"
    echo "   compose     ${COMPOSE_FILES[*]}"
    echo "   build_args  ${BUILD_ARGS[*]:-none}"
    [ "${GPU_VENDOR:-}" = "amd" ] && echo "   amd_gids=video:$HOST_AMD_VIDEO render:$HOST_AMD_RENDER"

    pushd rueckgrat > /dev/null
    if [ "${GPU_VENDOR:-}" = "amd" ]; then
        set_env_value HOST_AMD_VIDEO "$HOST_AMD_VIDEO"
        set_env_value HOST_AMD_RENDER "$HOST_AMD_RENDER"
    fi

    docker compose "${COMPOSE_FILES[@]}" stop node 2>/dev/null || true
    docker compose "${COMPOSE_FILES[@]}" \
        build ${DOCKER_QUIET_BUILD:-} ${NO_CACHE:-} "${BUILD_ARGS[@]}" node \
        || { echo "❌ Error: Docker compose build of node failed."; popd; exit 1; }
    docker compose "${COMPOSE_FILES[@]}" up -d node \
        || { echo "❌ Error: Docker compose up of node failed."; popd; exit 1; }
    popd > /dev/null
}

# deploy_cloudflared - Start the Cloudflare tunnel container (cloudflared) on this host
# Forwards to the hub under the hub's default hostname (HUB_HOST, rueckgrat.hub) and port
# Usage: deploy_cloudflared
# Uses: CLOUDFLARE_TUNNEL_TOKEN (from the host config), CLOUDFLARE_HUB_ADDR, CLOUDFLARE_HUB_PORT
deploy_cloudflared() {
    print_section
    echo "🐋 cloudflared..."

    local token="${CLOUDFLARE_TUNNEL_TOKEN:-}"
    [[ -n "$token" ]] || { echo "❌ Error: no Cloudflare tunnel token in the host config"; exit 1; }

    # inside the container 127.0.0.1 is the container itself, so a hub on this
    # same machine is reached through the docker host gateway instead
    local hub_addr="${CLOUDFLARE_HUB_ADDR:-}"
    if [[ -z "$hub_addr" ]] || is_local_host "$hub_addr"; then
        hub_addr="host-gateway"
    fi

    set_env_value CLOUDFLARE_TUNNEL_TOKEN "$token"
    set_env_value CLOUDFLARE_HUB_ADDR "$hub_addr"

    echo "   hub          rueckgrat.hub -> $hub_addr"
    echo "   port         ${CLOUDFLARE_HUB_PORT:-$HUB_PORT_DEFAULT}"

    pushd rueckgrat > /dev/null
    # --no-deps: don't pull caddy/hub onto this machine just because of depends_on
    docker compose --profile cloudflare up -d --no-deps cloudflared \
        || { echo "❌ Error: Docker compose up of cloudflared failed."; popd; exit 1; }
    popd > /dev/null
}

# set_env_value - Set or replace KEY=VALUE in a .env file
# Usage: set_env_value <key> <value> [file]
# Args:
#   $1 - Key
#   $2 - Value
#   $3 - File (default: .env)
set_env_value() {
    local key="$1"
    local value="$2"
    local file="${3:-$WORKING_DIR/rueckgrat/.env}"
    mkdir -p "$(dirname "$file")"
    touch "$file"
    if grep -q "^${key}=" "$file"; then
        sed -i "s|^${key}=.*|${key}=${value}|" "$file"
    else
        # make sure the last line is terminated before appending
        if [ -s "$file" ] && [ -n "$(tail -c1 "$file")" ]; then
            echo >> "$file"
        fi
        echo "${key}=${value}" >> "$file"
    fi
}

# node_get - the node's answer to a GET on this host, "" when it does not answer
# Usage: node_get <path>
node_get() {
    curl -fsS -m 10 "http://127.0.0.1:${NODE_PORT:-$NODE_PORT_DEFAULT}$1" 2>/dev/null
}

# wait_for_node - wait until the node answers (it loads its modules first, which can take a while)
# Usage: wait_for_node
wait_for_node() {
    local waited=0
    until node_get /health >/dev/null; do
        if (( waited >= NODE_START_WAIT_SECONDS )); then
            echo "❌ Error: the node does not answer on port ${NODE_PORT:-$NODE_PORT_DEFAULT} (docker logs rueckgrat_node)"
            exit 1
        fi
        (( waited % 30 == 0 )) && echo "   waiting for the node (${waited}s)..."
        sleep 5
        waited=$((waited + 5))
    done
}

# install_model - let the node install a registry model (POST /models/install: the node's ModelRegistry downloads it into
# the models folder the llama-servers mount, and answers when it is done), unless it is installed. A gated Hugging Face
# model needs HF_TOKEN. The size so far is shown while it downloads
# Usage: install_model <model name>
install_model() {
    local model="$1" url="http://127.0.0.1:${NODE_PORT:-$NODE_PORT_DEFAULT}" info out code pid dir mb
    info=$(node_get "/models/$(jq -rn --arg m "$model" '$m | @uri')") \
        || { echo "❌ Error: the node does not know the model $model (not in its registry?)"; exit 1; }
    if [[ "$(jq -r '.installed' <<< "$info")" == true ]]; then
        echo "   $model: already installed"
        return 0
    fi

    echo "   $model: downloading, this can take a while (docker logs -f rueckgrat_node shows it)"
    dir="$HOST_MODELS_DIR/$(jq -r '.install_path' <<< "$info")"
    out=$(mktemp)
    curl -sS -X POST "$url/models/install" -H "Content-Type: application/json" \
        -d "$(jq -nc --arg n "$model" '{name: $n}')" -o "$out" -w '%{http_code}' > "$out.code" &
    pid=$!
    while kill -0 "$pid" 2>/dev/null; do
        sleep 10
        mb=$(find "$dir" -name '*.part' -printf '%s\n' 2>/dev/null | awk '{s += $1} END {if (NR) printf "%d", s / 1048576}') || mb=""    # no folder yet
        [[ -n "$mb" ]] && echo "   $model: $mb MiB so far"
    done
    wait "$pid" || true
    code=$(cat "$out.code" 2>/dev/null)
    if [[ "$code" != 200 ]]; then
        echo "❌ Error: the node could not install $model (${code:-no answer}): $(jq -r '.detail // empty' "$out" 2>/dev/null)"
        echo "   a gated Hugging Face model needs a token (HF_TOKEN in rueckgrat/.env), and its licence accepted on huggingface.co"
        rm -f "$out" "$out.code"
        exit 1
    fi
    rm -f "$out" "$out.code"
    echo "   $model: installed"
}

# install_models - the GGUFs of the llama-servers of this host through the running node, before they start
# Usage: install_models
install_models() {
    local models=()
    $INSTALL_LLAMA && models+=("$INSTALL_LLAMA_MODEL")
    $INSTALL_INSTRUCT && models+=("$INSTALL_INSTRUCT_MODEL")
    [[ ${#models[@]} -gt 0 ]] || return 0

    print_section
    echo "📥 models..."
    wait_for_node
    local model
    for model in "${models[@]}"; do
        install_model "$model"
    done
}

# llama_compose_files - COMPOSE_FILES for this host's GPU (the AMD group ids exported and printed), for the llama-servers
llama_compose_files() {
    COMPOSE_FILES=(-f compose.yml)
    case "${GPU_VENDOR:-cpu}" in
        amd)
            COMPOSE_FILES+=(-f compose.amd.yml)
            HOST_AMD_VIDEO=$(getent group video | cut -d: -f3)
            HOST_AMD_RENDER=$(getent group render | cut -d: -f3)
            [ -n "$HOST_AMD_VIDEO" ] && [ -n "$HOST_AMD_RENDER" ] \
              || { echo "❌ Error: host video/render GIDs not found"; exit 1; }
            export HOST_AMD_VIDEO HOST_AMD_RENDER
            ;;
        nvidia) COMPOSE_FILES+=(-f compose.nvidia.yml) ;;
    esac

    echo "   vendor=${GPU_VENDOR:-cpu} backend=$LLAMA_SERVER_BACKEND"
    echo "   compose=${COMPOSE_FILES[*]}"
    [ "${GPU_VENDOR:-}" = "amd" ] && echo "   amd_gids=video:$HOST_AMD_VIDEO render:$HOST_AMD_RENDER"
    return 0
}

# deploy_instruct - Start the optional instruct LLM (its own llama-server, the compose service instruct-server, on its own port)
# Usage: deploy_instruct "model name"
# Args:
#   $1 - model name
deploy_instruct() {
    local LLM_MODEL="$1"

    print_section
    echo "🐋 instruct llama-server..."
    echo "running $LLM_MODEL on $LLAMA_SERVER_BACKEND"

    set_env_value HOST_MODELS_DIR "$HOST_MODELS_DIR"

    check_llama_server_backend "$LLAMA_SERVER_BACKEND"
    llama_compose_files

    set_env_value INSTRUCT_SERVER_PORT "${INSTRUCT_SERVER_PORT}"
    set_env_value INSTRUCT_SERVER_MODEL "$INSTRUCT_SERVER_MODEL"
    set_env_value INSTRUCT_SERVER_MAX_CONTEXT "${INSTRUCT_SERVER_MAX_CONTEXT}"
    set_env_value INSTRUCT_SERVER_GPU_LAYERS "${INSTRUCT_SERVER_GPU_LAYERS}"
    set_env_value INSTRUCT_SERVER_FLASH_ATTN "${INSTRUCT_SERVER_FLASH_ATTN}"
    set_env_value INSTRUCT_SERVER_TEMP "${INSTRUCT_SERVER_TEMP}"
    set_env_value INSTRUCT_SERVER_N_PARALLEL "${INSTRUCT_SERVER_N_PARALLEL}"
    set_env_value INSTRUCT_SERVER_EXTRA_ARGS "${INSTRUCT_SERVER_EXTRA_ARGS}"
    set_env_value LLAMA_SERVER_BACKEND "$LLAMA_SERVER_BACKEND"

    pushd rueckgrat > /dev/null
    docker compose "${COMPOSE_FILES[@]}" stop instruct-server 2>/dev/null || true
    docker compose "${COMPOSE_FILES[@]}" up -d instruct-server || { echo "❌ Error: Docker compose up of instruct-server failed."; popd; exit 1; }
    popd > /dev/null
}

# deploy_llama - Download/select LLM model and start llama-server
# Usage: deploy_llama "model name"
# Args:
#   $1 - model name
deploy_llama() {
    local LLM_MODEL="$1"

    print_section
    echo "🐋 llama-server..."
    echo "running $LLM_MODEL on $LLAMA_SERVER_BACKEND"

    set_env_value HOST_MODELS_DIR "$HOST_MODELS_DIR"

    check_llama_server_backend "$LLAMA_SERVER_BACKEND"
    llama_compose_files

    set_env_value LLAMA_SERVER_MAX_CONTEXT "${LLAMA_SERVER_MAX_CONTEXT}"
    set_env_value LLAMA_SERVER_GPU_LAYERS "${LLAMA_SERVER_GPU_LAYERS}"
    set_env_value LLAMA_SERVER_FLASH_ATTN "${LLAMA_SERVER_FLASH_ATTN}"
    set_env_value LLAMA_SERVER_TEMP "${LLAMA_SERVER_TEMP}"
    set_env_value LLAMA_SERVER_N_PARALLEL "${LLAMA_SERVER_N_PARALLEL}"
    set_env_value LLAMA_SERVER_EXTRA_ARGS "${LLAMA_SERVER_EXTRA_ARGS}"

    pushd rueckgrat > /dev/null
    set_env_value LLAMA_SERVER_MODEL "$LLAMA_SERVER_MODEL"
    
    set_env_value LLAMA_SERVER_BACKEND "$LLAMA_SERVER_BACKEND"
    if [ "${GPU_VENDOR:-}" = "amd" ]; then
        set_env_value HOST_AMD_VIDEO "$HOST_AMD_VIDEO"
        set_env_value HOST_AMD_RENDER "$HOST_AMD_RENDER"
    fi    

    docker compose "${COMPOSE_FILES[@]}" stop llama-server 2>/dev/null || true
    docker compose "${COMPOSE_FILES[@]}" build ${DOCKER_QUIET_BUILD:-} ${NO_CACHE:-} llama-server || { echo "❌ Error: Docker compose build of llama-server failed."; popd; exit 1; }
    docker compose "${COMPOSE_FILES[@]}" up -d llama-server || { echo "❌ Error: Docker compose up of llama-server failed."; popd; exit 1; }
    popd > /dev/null
}

# deploy_chat_native - Install Chat (Native)
# Usage: deploy_chat_native
# No arguments
deploy_chat_native() {
    # libmpv2 and GStreamer: the cameras tool's video player (#273, flet-video in the full desktop client)
    install_dependencies python3 python3.13-venv alsa-utils libportaudio2 portaudio19-dev libmpv2 libgstreamer-plugins-base1.0-0

    print_section
    echo "📦 chat..."

    pushd rueckgrat/chat > /dev/null

    CERT_NAME="rueckgrat-caddy.cert"
    CERT_DEST_SSH="$HOME/.ssh/$CERT_NAME"
    CERT_DEST_ASSETS="$PWD/assets/$CERT_NAME"

    mkdir -p "$HOME/.ssh" assets

    if [[ -n "${CADDY_CERT:-}" ]]; then
        echo "🔑 Installing certificate from: $CADDY_CERT"
        cp -f "$CADDY_CERT" "$CERT_DEST_SSH"
        cp -f "$CADDY_CERT" "$CERT_DEST_ASSETS"
        chmod 644 "$CERT_DEST_SSH" "$CERT_DEST_ASSETS"
        echo "✅ Certificate installed to $CERT_DEST_SSH and $CERT_DEST_ASSETS"
    elif [[ -f "$CERT_DEST_SSH" ]]; then
        echo "⚠️ Warning: Using existing certificate: $CERT_DEST_SSH"
        cp -f "$CERT_DEST_SSH" "$CERT_DEST_ASSETS"
        chmod 644 "$CERT_DEST_ASSETS"
    elif [[ -f "$CERT_DEST_ASSETS" ]]; then
        echo "⚠️ Warning: Using existing certificate: $CERT_DEST_ASSETS"
        cp -f "$CERT_DEST_ASSETS" "$CERT_DEST_SSH"
        chmod 644 "$CERT_DEST_SSH"
    else
        echo "❌ Error: No certificate path provided and neither $CERT_DEST_SSH nor $CERT_DEST_ASSETS found."
        popd > /dev/null
        exit 1
    fi

    [ -x .venv/bin/python ] || { rm -rf .venv; python3 -m venv .venv; }
    source .venv/bin/activate
    .venv/bin/python -m pip install -r requirements_desktop.txt

    popd > /dev/null
}

# surveillance_packages - the system packages of the surveillance client for this distro: the video player (libmpv),
# its media backend (GStreamer) and PortAudio for push-to-talk (sounddevice records the mic, #273)
# Usage: surveillance_packages
# Output: package names, space separated
surveillance_packages() {
    case "$DISTRO" in
        *debian*|*ubuntu*) echo "libmpv2 libgstreamer-plugins-base1.0-0 libportaudio2" ;;
        *fedora*|*rhel*|*centos*|*rocky*|*alma*) echo "mpv-libs gstreamer1-plugins-base portaudio" ;;
        *arch*) echo "mpv gst-plugins-base portaudio" ;;
        *suse*|*opensuse*) echo "libmpv2 gstreamer-plugins-base libportaudio2" ;;
        *) echo "❌ Error: Unsupported distro $DISTRO" >&2; return 1 ;;
    esac
}

# deploy_surveillance_native - Install the surveillance client (native), like deploy_chat_native: system packages, venv, requirements.
# Independent of chat: its own settings file (the hub's host and port written here), it trusts the hub's certificate on first use.
# Usage: deploy_surveillance_native
deploy_surveillance_native() {
    local pkgs=() pkg line
    line="$(surveillance_packages)" || exit 1
    read -ra pkgs <<< "$line"
    for pkg in "${pkgs[@]}"; do
        eval "${pkg_check[$pkg]:-command -v $pkg &> /dev/null}" && continue
        package_available "$pkg" || {
            echo "❌ Error: your distro has no package $pkg (the surveillance client's video player needs libmpv.so.2, on Fedora it is in RPM Fusion)"
            exit 1
        }
    done
    install_dependencies python3 python3.13-venv "${pkgs[@]}"
    lib_installed libmpv.so.2 || echo "⚠️ Warning: libmpv.so.2 not found, the surveillance client can not play video"

    print_section
    echo "📦 surveillance..."

    pushd rueckgrat/surveillance > /dev/null

    [ -x .venv/bin/python ] || { rm -rf .venv; python3 -m venv .venv; }
    .venv/bin/python -m pip install -r requirements.txt

    # its own settings: the hub. an IP address gets the hub's name, the certificate is made for the name
    if [[ -n "${SURVEILLANCE_HUB_HOST:-}" ]]; then
        local hub_host="$SURVEILLANCE_HUB_HOST"
        if [[ "$hub_host" =~ ^[0-9]+(\.[0-9]+){3}$ ]]; then
            local hosts_file="${HOSTS_FILE:-/etc/hosts}"
            grep -qFw "$SURVEILLANCE_HUB_HOST_DEFAULT" "$hosts_file" \
                || echo "$hub_host $SURVEILLANCE_HUB_HOST_DEFAULT" | sudo tee -a "$hosts_file" > /dev/null
            hub_host="$SURVEILLANCE_HUB_HOST_DEFAULT"
        fi
        .venv/bin/python -m app.surveillance_config "$hub_host" "${SURVEILLANCE_HUB_PORT:-$SURVEILLANCE_HUB_PORT_DEFAULT}"
    fi

    popd > /dev/null
    echo "✅ Surveillance client installed, start it with: cd rueckgrat/surveillance && ./run.sh"
}

# dist_suffix - Version part of the build file names in dist/ (APK and Linux packages)
# Usage: dist_suffix
# Output: "-<tag>" when HEAD is exactly a tag (a release, or a detached checkout of one, as in CI),
#         otherwise "-<hash>" (without a tag just -<hash>, outside a git checkout nothing)
dist_suffix() {
    local ref
    ref="$(git -C "$WORKING_DIR" describe --tags --exact-match HEAD 2>/dev/null || true)"
    if [[ -z "$ref" ]]; then
        ref="$(git -C "$WORKING_DIR" rev-parse --short HEAD 2>/dev/null || true)"
    fi
    [[ -n "$ref" ]] && echo "-$ref"
    return 0
}

# prepare_flet_build - Everything a flet build of the chat or surveillance client needs: the build tools, the caddy
# certificate and the credit files in assets/ and the app's venv with the flet CLI.
# Usage: prepare_flet_build APP TITLE [PKG ...]
# Args:
#   $1 - APP: chat or surveillance, the folder in rueckgrat/
#   $2 - TITLE: the section title printed before the work starts
#   $@ - more packages the build needs, installed together with python
# Returns: 1 if the flet build tools could not be installed
prepare_flet_build() {
    local app_dir="$WORKING_DIR/rueckgrat/$1" title="$2"
    shift 2
    local cert="$WORKING_DIR/rueckgrat/caddy/rueckgrat-caddy.cert"

    # only check sudo if something has to be installed
    local pkg missing=false
    for pkg in python3 python3.13-venv "$@"; do
        eval "${pkg_check[$pkg]:-command -v $pkg &> /dev/null}" || missing=true
    done
    if $missing; then get_sudo_user; fi
    install_dependencies python3 python3.13-venv "$@"

    print_section
    echo "$title"

    # the app trusts the hub through the caddy cert bundled in assets/
    mkdir -p "$app_dir/assets"
    if [[ -f "$cert" ]]; then
        cp -f "$cert" "$app_dir/assets/rueckgrat-caddy.cert"
    elif [[ -f "$app_dir/assets/rueckgrat-caddy.cert" ]]; then
        echo "⚠️ Warning: $cert not found, using the older copy in assets/ (it may not match the hub)"
    else
        echo "⚠️ Warning: no caddy certificate yet ($cert is missing)."
        echo "   The normal install generates it. Without it the app will not trust the hub."
    fi

    # the Credits and Licenses settings pages read these, the build has no project root
    cp -f "$WORKING_DIR/CREDITS.md" "$WORKING_DIR/THIRD_PARTY_LICENSES.md" "$WORKING_DIR/changelog.md" "$app_dir/assets/" \
        || echo "⚠️ Warning: could not copy the credits/license files, the app will show them as not found"

    # same venv as the native client; chat's requirements_desktop.txt and the surveillance's requirements.txt bring the flet CLI
    local requirements="$app_dir/requirements_desktop.txt"
    [[ -f "$requirements" ]] || requirements="$app_dir/requirements.txt"
    [ -x "$app_dir/.venv/bin/python" ] || { rm -rf "$app_dir/.venv"; python3 -m venv "$app_dir/.venv"; }
    if ! "$app_dir/.venv/bin/python" -m pip install -r "$requirements"; then
        echo "❌ Error: could not install the flet build tools"
        return 1
    fi
}

# build_chat_apk - Build the Android APK of the chat client on this machine, if the
# config says so ("chat_apk": true). Old configs without the key count as false.
# flet build downloads Flutter, a JDK and the Android SDK itself the first time (several GB).
# Usage: build_chat_apk [force]
# Args:
#   $1 - force: "true" builds without looking at the config at all (used by --apk)
# Returns: 1 if the build failed (the normal install flow ignores that, the hosts are deployed already)
# Output: $WORKING_DIR/dist/rueckgrat-chat<suffix>.apk, the suffix is dist_suffix
build_chat_apk() {
    local force="${1:-false}"
    if [[ "$force" != true ]]; then
        [[ "$(jq -r '.chat_apk // false' "$CONFIG_FILE")" == "true" ]] || return 0
    fi

    local chat_dir="$WORKING_DIR/rueckgrat/chat"
    local apk_src="$chat_dir/build/apk/chat.apk"
    local apk_dest="$WORKING_DIR/dist/rueckgrat-chat$(dist_suffix).apk"

    prepare_flet_build chat "📱 chat apk..." || return 1

    pushd "$chat_dir" > /dev/null

    # -y: let flet install Flutter/JDK/Android SDK without asking, otherwise flet asks itself
    local flet_args=(build apk)
    if $YES; then flet_args+=(--yes); fi

    if ! { .venv/bin/flet clean && .venv/bin/flet "${flet_args[@]}"; }; then
        echo "❌ Error: flet build apk failed (see output above)"
        popd > /dev/null
        return 1
    fi
    popd > /dev/null

    if [[ ! -f "$apk_src" ]]; then
        echo "❌ Error: build finished but $apk_src is missing"
        return 1
    fi

    mkdir -p "$(dirname "$apk_dest")"
    cp -f "$apk_src" "$apk_dest"
    echo "✅ APK: $apk_dest"
    echo "💡 install it on a phone with USB debugging: adb install -r $apk_dest"
}

# Pinned tools of build_linux_packages (release assets, sha256 of the files)
readonly NFPM_VERSION="2.49.0"
readonly NFPM_SHA256_X86_64="2afaa5ffb5e3493402e31e7c67a5a1fb42133e3f66fc315ca0051934125561c7"
readonly NFPM_SHA256_AARCH64="d4eee71839e92c68cbd3b101640bad32d2856fc551acae0635be9118e48c9d9c"
readonly APPIMAGETOOL_VERSION="1.9.1"
readonly APPIMAGETOOL_SHA256_X86_64="ed4ce84f0d9caff66f50bcca6ff6f35aae54ce8135408b3fa33abfc3cb384eb0"
readonly APPIMAGETOOL_SHA256_AARCH64="f0837e7448a0c1e4e650a93bb3e85802546e60654ef287576f46c71c126a9158"

# fetch_verified - Download a file unless the cached copy already has the expected sha256
# Usage: fetch_verified URL SHA256 DEST
# Returns: 1 if the download failed or the checksum does not match (nothing is left behind then)
fetch_verified() {
    local url="$1" sha="$2" dest="$3"
    if [[ -f "$dest" ]] && echo "$sha  $dest" | sha256sum -c --status; then return 0; fi
    mkdir -p "$(dirname "$dest")"
    if ! { curl -fsSL -o "$dest" "$url" && echo "$sha  $dest" | sha256sum -c --status; }; then
        rm -f "$dest"
        echo "❌ Error: could not download $url or its checksum does not match"
        return 1
    fi
}

# build_linux_packages - Build the desktop chat or surveillance client for Linux with flet and pack it as
# .deb (Debian, Ubuntu), .rpm (Fedora, RHEL, openSUSE), .pkg.tar.zst (Arch), .tar.gz (any distro) and
# .AppImage (any distro, best effort). nfpm and appimagetool are downloaded once to ~/.cache/rueckgrat.
# flet build only builds for the CPU of this machine, and it needs the GTK 3 development files.
# Usage: build_linux_packages APP
# Args:
#   $1 - APP: chat or surveillance
# Returns: 1 if the build or a package failed
# Output: $WORKING_DIR/dist/rueckgrat-<app><suffix>-<cpu>.<deb|rpm|pkg.tar.zst|tar.gz|AppImage>,
#         the suffix is dist_suffix, the package version is the newest one in changelog.md
build_linux_packages() {
    local app="$1"
    local app_dir="$WORKING_DIR/rueckgrat/$app"
    local bundle="$app_dir/build/linux"
    local pkg="rueckgrat-$app" id="com.flet.$app"
    # what differs: the menu name, the description, more build tools and the libraries the packages depend on (see
    # the nfpm config below). the surveillance's video player (flet-video) links libmpv
    local title description build_tools=()
    case "$app" in
        chat) title="Rückgrat"; description="Rückgrat chat, the desktop client of the self-hosted AI platform Rückgrat" ;;
        surveillance) title="Rückgrat Surveillance"; description="Rückgrat surveillance, the camera app of the self-hosted AI platform Rückgrat"
            build_tools=(libmpv-dev) ;;
        *) echo "❌ Error: no Linux packages for $app"; return 1 ;;
    esac
    local cpu nfpm_arch nfpm_asset nfpm_sha ai_sha
    cpu="$(uname -m)"
    case "$cpu" in
        x86_64) nfpm_arch=amd64; nfpm_asset=x86_64; nfpm_sha="$NFPM_SHA256_X86_64"; ai_sha="$APPIMAGETOOL_SHA256_X86_64" ;;
        aarch64|arm64) cpu=aarch64; nfpm_arch=arm64; nfpm_asset=arm64; nfpm_sha="$NFPM_SHA256_AARCH64"; ai_sha="$APPIMAGETOOL_SHA256_AARCH64" ;;
        *) echo "❌ Error: no Linux packages for the CPU $cpu"; return 1 ;;
    esac
    local dest="$WORKING_DIR/dist/$pkg$(dist_suffix)-$cpu"
    mkdir -p "$(dirname "$dest")"    # a fresh checkout (CI) has no dist/ yet
    local version
    version="$(awk '/^[0-9]+\.[0-9]+\.[0-9]+$/ {print; exit}' "$WORKING_DIR/changelog.md" 2>/dev/null)"
    version="${version:-0.0.0}"
    local cache="${XDG_CACHE_HOME:-$HOME/.cache}/rueckgrat"

    prepare_flet_build "$app" "🐧 $app linux packages..." curl ninja-build libgtk-3-dev clang cmake pkg-config "${build_tools[@]}" || return 1

    # the packages are made from a fresh flet build, like the apk
    pushd "$app_dir" > /dev/null
    local flet_args=(build linux)
    if $YES; then flet_args+=(--yes); fi
    if ! { .venv/bin/flet clean && .venv/bin/flet "${flet_args[@]}"; }; then
        echo "❌ Error: flet build linux failed (see output above)"
        popd > /dev/null
        return 1
    fi
    popd > /dev/null
    if [[ ! -x "$bundle/$app" ]]; then
        echo "❌ Error: build finished but $bundle/$app is missing"
        return 1
    fi

    local nfpm="$cache/nfpm-$NFPM_VERSION/nfpm"
    local nfpm_url="https://github.com/goreleaser/nfpm/releases/download/v$NFPM_VERSION/nfpm_${NFPM_VERSION}_Linux_$nfpm_asset.tar.gz"
    local nfpm_tar="$cache/nfpm-$NFPM_VERSION.tar.gz"
    if [[ ! -x "$nfpm" ]]; then
        fetch_verified "$nfpm_url" "$nfpm_sha" "$nfpm_tar" || return 1
        mkdir -p "$(dirname "$nfpm")"
        tar -xzf "$nfpm_tar" -C "$(dirname "$nfpm")" nfpm || return 1
    fi

    # flet already ships the desktop entry and the icons in the bundle's share/; the entry points
    # at the launcher (/usr/bin/rueckgrat-<app>) and gets the app's name
    local stage="$app_dir/build/linux-pkg"
    local desktop="$stage/$id.desktop"
    rm -rf "$stage"
    mkdir -p "$stage"
    sed "s/^Name=.*/Name=$title/; s/^Exec=.*/Exec=$pkg %U/" "$bundle/share/applications/$id.desktop" > "$desktop"

    # the dependencies per packager, the GTK 3 and PortAudio (sounddevice) names differ: rpm asks for the libraries
    # themselves, as Fedora and openSUSE name the packages differently. chat plays sound with aplay and notifies with gdbus
    local deb_deps='"libgtk-3-0t64 | libgtk-3-0", "libportaudio2"' rpm_deps='"libgtk-3.so.0()(64bit)", "libportaudio.so.2()(64bit)"'
    local arch_deps='"gtk3", "portaudio"' deb_recommends="" rpm_recommends="" arch_recommends=""
    if [[ $app == chat ]]; then
        deb_recommends='"alsa-utils", "libglib2.0-bin"'; rpm_recommends='"alsa-utils", "/usr/bin/gdbus"'; arch_recommends='"alsa-utils", "glib2"'
    else
        # flet-video links the build machine's libmpv: libmpv.so.2 (Debian 12+, Ubuntu 24.04+), libmpv.so.1 on older ones
        local mpv
        mpv="$(readelf -d "$bundle"/lib/*.so 2>/dev/null | grep -o 'libmpv\.so\.[0-9]*' | head -n 1 || true)"
        mpv="${mpv:-libmpv.so.2}"
        deb_deps+=", \"libmpv${mpv##*.}\", \"libgstreamer-plugins-base1.0-0\""
        rpm_deps+=", \"$mpv()(64bit)\", \"libgstapp-1.0.so.0()(64bit)\""
        arch_deps+=', "mpv", "gst-plugins-base"'
    fi

    # one nfpm config for deb, rpm and archlinux
    {
        cat <<EOF
name: $pkg
arch: $nfpm_arch
platform: linux
version: $version
maintainer: Martin A. Loga
description: $description
homepage: https://github.com/tanzfisch/Rueckgrat
license: AGPL-3.0-or-later
rpm:
  buildhost: localhost
overrides:
  deb:
    depends: [$deb_deps]
    recommends: [$deb_recommends]
  rpm:
    depends: [$rpm_deps]
    recommends: [$rpm_recommends]
  archlinux:
    depends: [$arch_deps]
    recommends: [$arch_recommends]
contents:
  - src: $bundle
    dst: /opt/$pkg
    type: tree
  - src: /opt/$pkg/$app
    dst: /usr/bin/$pkg
    type: symlink
  - src: $desktop
    dst: /usr/share/applications/$id.desktop
EOF
        local icon
        for icon in "$bundle"/share/icons/hicolor/*/apps/$id.png; do
            echo "  - src: $icon"
            echo "    dst: /usr/${icon#"$bundle"/}"
        done
    } > "$stage/nfpm.yaml"

    local ok=true ext
    for ext in deb rpm archlinux; do
        local file="$dest.$ext"
        [[ $ext == archlinux ]] && file="$dest.pkg.tar.zst"
        rm -f "$file"
        if "$nfpm" pkg --config "$stage/nfpm.yaml" --packager "$ext" --target "$file" > /dev/null; then
            echo "✅ $ext: $file"
        else
            echo "❌ Error: nfpm could not build the $ext package"
            ok=false
        fi
    done

    # for every other distro: unpack anywhere and run ./<app>, share/ holds the desktop entry and icons
    if tar --owner=0 --group=0 --transform "s,^linux,$pkg," -czf "$dest.tar.gz" -C "$app_dir/build" linux; then
        echo "✅ tar.gz: $dest.tar.gz"
    else
        echo "❌ Error: could not build the tar.gz"
        ok=false
    fi

    # an AppImage is the bundle plus AppRun; needs no fuse here, extract-and-run is enough
    local ai="$cache/appimagetool-$APPIMAGETOOL_VERSION-$cpu"
    local appdir="$stage/AppDir"
    if fetch_verified "https://github.com/AppImage/appimagetool/releases/download/$APPIMAGETOOL_VERSION/appimagetool-$cpu.AppImage" "$ai_sha" "$ai"; then
        chmod +x "$ai"
        cp -al "$bundle" "$appdir"
        printf '#!/bin/sh\nexec "$(dirname "$(readlink -f "$0")")/%s" "$@"\n' "$app" > "$appdir/AppRun"
        chmod +x "$appdir/AppRun"
        sed "s/^Exec=.*/Exec=$app %U/" "$desktop" > "$appdir/$id.desktop"
        cp "$bundle/share/icons/hicolor/256x256/apps/$id.png" "$appdir/"
        rm -f "$dest.AppImage"
        if ARCH="$cpu" APPIMAGE_EXTRACT_AND_RUN=1 "$ai" "$appdir" "$dest.AppImage" > "$stage/appimagetool.log" 2>&1; then
            echo "✅ AppImage: $dest.AppImage"
        else
            echo "⚠️ Warning: could not build the AppImage, see $stage/appimagetool.log"
        fi
    fi

    rm -rf "$appdir"
    $ok
}

# prep_data_dirs - creates essential directories
# Usage: prep_data_dirs
# No arguments
prep_data_dirs() {
    if [[ -d "$HOST_MODELS_DIR" ]]; then
        return
    fi    
    echo "prep $HOST_MODELS_DIR ..."
    sudo mkdir -p "$HOST_MODELS_DIR"
    sudo chown -R root:root "$HOST_MODELS_DIR"
    sudo chmod -R 777 "$HOST_MODELS_DIR"
}

check_docker_group() {
    [ "$(id -u)" -eq 0 ] && return 0                     # root needs no group
    groups | grep -qw docker && return 0                 # current login already has it

    if id -nG "$SUDO_USER" | grep -qw docker; then
        # member in /etc/group (e.g. docker was just installed), but this login
        # predates that. Run every docker call through sg so it works right now.
        docker() { sg docker -c "$(printf '%q ' docker "$@")"; }
        echo "ℹ️ docker group not active in this login yet, using sg docker for this run"
        return 0
    fi

    echo "❌ Error: User not in docker group. Run: sudo usermod -aG docker $SUDO_USER, then log out and back in" >&2
    exit 1
}

# resolve_model_file - print container path of the GGUF llama-server should load
# Usage: resolve_model_file <model name>
# Uses llama.model_file from the registry, else the first .gguf in files
resolve_model_file() {
    local model="$1" rel
    rel=$(jq -r --arg k "$model" '
        .[$k] as $m
        | ($m.llama.model_file
            // ($m.files // [] | map(select(.source | endswith(".gguf"))) | first // empty
                | (if .path == "" then "" else .path + "/" end) + (.source | split("/") | last)))
        | $m.install_path + "/" + .
    ' "$REGISTRY_JSON")
    [[ -n "$rel" && "$rel" != "null" ]] || return 1
    echo "$CONTAINER_MODELS_DIR/$rel"
}

# parse_host_config - set INSTALL_* flags from one host JSON object
# Usage: parse_host_config '<host json>'
parse_host_config() {
    local host_config="$1"
    [[ -n "$host_config" ]] || { echo "❌ Error: host_config is empty" >&2; exit 1; }
    [[ -f "${REGISTRY_JSON:-}" ]] || { echo "❌ Error: REGISTRY_JSON not set or missing" >&2; exit 1; }

    INSTALL_CHAT=false
    INSTALL_SURVEILLANCE=false
    SURVEILLANCE_HUB_HOST=""
    SURVEILLANCE_HUB_PORT=""
    INSTALL_HUB=false
    INSTALL_NODE=false
    INSTALL_LLAMA=false
    INSTALL_IMAGE_GEN=false
    INSTALL_TTS=false
    TTS_MODEL="chatterbox_multilingual"
    INSTALL_STT=false
    INSTALL_EMBEDDING=false
    INSTALL_DECISION=false
    INSTALL_CAMERAS=false
    reset_instruct
    HF_TOKEN=""
    INSTALL_CLOUDFLARED=false
    CLOUDFLARE_TUNNEL_TOKEN=""
    CLOUDFLARE_HUB_ADDR=""
    CLOUDFLARE_HUB_PORT=""
    INSTALL_LLAMA_MODEL=""
    HUB_PORT=""
    SIGNUP_MODE=""
    HUB_SECRET_KEY=""
    HUB_FETCH_ALLOW=""
    HUB_NOMAD_URL=""
    HUB_FILE_SHARE="$HUB_FILE_SHARE_DEFAULT"
    HUB_FILE_SHARE_EXCLUDE=""
    HUB_SMB_PORT=""
    HUB_MAINTENANCE_START=""
    HUB_MAINTENANCE_END=""
    HUB_MAINTENANCE_BATCH=""
    HUB_MAINTENANCE_INTERVAL=""
    HUB_MAINTENANCE_SMALL_BATCH=""
    HUB_TASKS_MAX=""
    HUB_TASKS_MIN_INTERVAL=""
    STT_WORKERS=""
    NODE_PORT=""
    LLAMA_SERVER_PORT=""
    LLAMA_SERVER_MODEL=""
    LLAMA_SERVER_MAX_CONTEXT="${LLAMA_SERVER_MAX_CONTEXT_DEFAULT}"
    LLAMA_SERVER_GPU_LAYERS="${LLAMA_SERVER_GPU_LAYERS_DEFAULT}"
    LLAMA_SERVER_FLASH_ATTN="${LLAMA_SERVER_FLASH_ATTN_DEFAULT}"
    LLAMA_SERVER_TEMP="${LLAMA_SERVER_TEMP_DEFAULT}"
    LLAMA_SERVER_N_PARALLEL="${LLAMA_SERVER_N_PARALLEL_DEFAULT}"
    LLAMA_SERVER_EXTRA_ARGS=""

    if echo "$host_config" | jq -e '.hub' >/dev/null; then
        INSTALL_HUB=true
        HUB_PORT=$(echo "$host_config" | jq -r '.hub.port // empty')
        SIGNUP_MODE=$(echo "$host_config" | jq -r '.hub.signup_mode // empty')
        HUB_SECRET_KEY=$(echo "$host_config" | jq -r '.hub.secret_key // empty')
        HUB_FETCH_ALLOW=$(echo "$host_config" | jq -r '.hub.fetch_allow // empty')
        HUB_NOMAD_URL=$(echo "$host_config" | jq -r '.hub.nomad_url // empty')
        HUB_FILE_SHARE=$(echo "$host_config" | jq -r --arg none "$HUB_FILE_SHARE_DEFAULT" \
            '.hub.file_share.kind // $none | if IN("webdav", "smb") then . else $none end')
        HUB_FILE_SHARE_EXCLUDE=$(echo "$host_config" | jq -r '.hub.file_share.exclude // empty')
        HUB_FILE_SHARE_EXCLUDE="${HUB_FILE_SHARE_EXCLUDE:-$HUB_FILE_SHARE_EXCLUDE_DEFAULT}"
        HUB_SMB_PORT=$(echo "$host_config" | jq -r '.hub.file_share.port // empty')
        HUB_SMB_PORT="${HUB_SMB_PORT:-$HUB_SMB_PORT_DEFAULT}"
        # configs from before these options have no "maintenance" -> the defaults
        HUB_MAINTENANCE_START=$(echo "$host_config" | jq -r '.hub.maintenance.start // empty')
        HUB_MAINTENANCE_END=$(echo "$host_config" | jq -r '.hub.maintenance.end // empty')
        HUB_MAINTENANCE_BATCH=$(echo "$host_config" | jq -r '.hub.maintenance.batch // empty')
        HUB_MAINTENANCE_INTERVAL=$(echo "$host_config" | jq -r '.hub.maintenance.interval // empty')
        HUB_MAINTENANCE_SMALL_BATCH=$(echo "$host_config" | jq -r '.hub.maintenance.small_batch // empty')
        # configs from before #170 have no "tasks" -> the defaults
        HUB_TASKS_MAX=$(echo "$host_config" | jq -r '.hub.tasks.max // empty')
        HUB_TASKS_MIN_INTERVAL=$(echo "$host_config" | jq -r '.hub.tasks.min_interval // empty')
    fi

    if echo "$host_config" | jq -e '.chat' >/dev/null; then
        INSTALL_CHAT=true
    fi

    if echo "$host_config" | jq -e '.surveillance' >/dev/null; then
        INSTALL_SURVEILLANCE=true
        # configs without the hub: the client asks for it at its first start
        SURVEILLANCE_HUB_HOST=$(echo "$host_config" | jq -r '.surveillance.hub_host // empty')
        SURVEILLANCE_HUB_PORT=$(echo "$host_config" | jq -r '.surveillance.hub_port // empty')
    fi

    if echo "$host_config" | jq -e '.cloudflared' >/dev/null; then
        INSTALL_CLOUDFLARED=true
        CLOUDFLARE_HUB_ADDR=$(echo "$host_config" | jq -r '.cloudflared.hub_addr // empty')
        CLOUDFLARE_HUB_PORT=$(echo "$host_config" | jq -r '.cloudflared.hub_port // empty')
        CLOUDFLARE_TUNNEL_TOKEN=$(echo "$host_config" | jq -r '.cloudflared.token // empty')
    fi

    if echo "$host_config" | jq -e '.node' >/dev/null; then
        INSTALL_NODE=true
        NODE_PORT=$(echo "$host_config" | jq -r '.node.port // empty')
        HF_TOKEN=$(echo "$host_config" | jq -r '.node.hf_token // empty')

        local item type name reg
        while IFS= read -r item; do
            [[ -z "$item" ]] && continue
            type=$(echo "$item" | jq -r '.type')
            name=$(echo "$item" | jq -r '.name')
            if [[ "$type" != "text_to_instruct" && ( "$type" == "text_to_text" || "$name" == "llama_server" || "$name" == "llama-server" ) ]]; then
                INSTALL_LLAMA=true
                INSTALL_LLAMA_MODEL=$(echo "$item" | jq -r '.model // empty')
                LLAMA_SERVER_PORT=$(echo "$item" | jq -r '.port // empty')

                # precedence: host config > registry llama block > install.sh default
                reg=$(jq -c --arg k "$INSTALL_LLAMA_MODEL" '.[$k].llama // {}' "$REGISTRY_JSON")
                eval "$(jq -r --argjson r "$reg" '
                    def pick(k): (.[k] // $r[k] // empty) | tostring | @sh;
                    "LLAMA_SERVER_MAX_CONTEXT_CFG=\(pick("max_context"))",
                    "LLAMA_SERVER_GPU_LAYERS_CFG=\(pick("gpu_layers"))",
                    "LLAMA_SERVER_FLASH_ATTN_CFG=\(pick("flash_attn"))",
                    "LLAMA_SERVER_TEMP_CFG=\(pick("temp"))",
                    "LLAMA_SERVER_N_PARALLEL_CFG=\(pick("n_parallel"))",
                    "LLAMA_SERVER_EXTRA_ARGS_CFG=\(pick("extra_args"))"
                ' <<< "$item")"

                LLAMA_SERVER_MAX_CONTEXT="${LLAMA_SERVER_MAX_CONTEXT_CFG:-$LLAMA_SERVER_MAX_CONTEXT_DEFAULT}"
                LLAMA_SERVER_GPU_LAYERS="${LLAMA_SERVER_GPU_LAYERS_CFG:-$LLAMA_SERVER_GPU_LAYERS_DEFAULT}"
                LLAMA_SERVER_FLASH_ATTN="${LLAMA_SERVER_FLASH_ATTN_CFG:-$LLAMA_SERVER_FLASH_ATTN_DEFAULT}"
                LLAMA_SERVER_TEMP="${LLAMA_SERVER_TEMP_CFG:-$LLAMA_SERVER_TEMP_DEFAULT}"
                LLAMA_SERVER_N_PARALLEL="${LLAMA_SERVER_N_PARALLEL_CFG:-$LLAMA_SERVER_N_PARALLEL_DEFAULT}"
                LLAMA_SERVER_EXTRA_ARGS="${LLAMA_SERVER_EXTRA_ARGS_CFG:-}"

                LLAMA_SERVER_MODEL=$(resolve_model_file "$INSTALL_LLAMA_MODEL") \
                    || { echo "❌ Error: no GGUF found for $INSTALL_LLAMA_MODEL in $REGISTRY_JSON" >&2; exit 1; }
            fi
            if [[ "$type" == "text_to_instruct" ]]; then
                INSTALL_INSTRUCT=true
                # host config > install.sh default (reset_instruct)
                INSTALL_INSTRUCT_MODEL=$(echo "$item" | jq -r --arg d "$INSTALL_INSTRUCT_MODEL" '.model // $d')
                eval "$(echo "$item" | jq -r --arg p "$INSTRUCT_SERVER_PORT" --arg c "$INSTRUCT_SERVER_MAX_CONTEXT" \
                    --arg g "$INSTRUCT_SERVER_GPU_LAYERS" --arg f "$INSTRUCT_SERVER_FLASH_ATTN" --arg t "$INSTRUCT_SERVER_TEMP" \
                    --arg n "$INSTRUCT_SERVER_N_PARALLEL" --arg e "$INSTRUCT_SERVER_EXTRA_ARGS" '
                    "INSTRUCT_SERVER_PORT=\(.port // $p | tostring | @sh)",
                    "INSTRUCT_SERVER_MAX_CONTEXT=\(.max_context // $c | tostring | @sh)",
                    "INSTRUCT_SERVER_GPU_LAYERS=\(.gpu_layers // $g | tostring | @sh)",
                    "INSTRUCT_SERVER_FLASH_ATTN=\(.flash_attn // $f | tostring | @sh)",
                    "INSTRUCT_SERVER_TEMP=\(.temp // $t | tostring | @sh)",
                    "INSTRUCT_SERVER_N_PARALLEL=\(.n_parallel // $n | tostring | @sh)",
                    "INSTRUCT_SERVER_EXTRA_ARGS=\(.extra_args // $e | tostring | @sh)"')"
                INSTRUCT_SERVER_MODEL=$(resolve_model_file "$INSTALL_INSTRUCT_MODEL") \
                    || { echo "❌ Error: no GGUF found for $INSTALL_INSTRUCT_MODEL in $REGISTRY_JSON" >&2; exit 1; }
            fi
            if [[ "$type" == "text_to_image" || "$name" == "image_gen" ]]; then
                INSTALL_IMAGE_GEN=true
            fi
            if [[ "$type" == "text_to_speech" || "$name" == "tts" ]]; then
                INSTALL_TTS=true
                # configs from before this option have no "model" -> chatterbox (English)
                TTS_MODEL=$(echo "$item" | jq -r '.model // "chatterbox"')
                if [[ "$TTS_MODEL" != "chatterbox" && "$TTS_MODEL" != "chatterbox_multilingual" ]]; then
                    echo "⚠️ Warning: unknown tts model $TTS_MODEL, using chatterbox" >&2
                    TTS_MODEL="chatterbox_multilingual"
                fi
            fi
            if [[ "$type" == "speech_to_text" || "$name" == "stt" ]]; then
                INSTALL_STT=true
                STT_WORKERS=$(echo "$item" | jq -r '.workers // empty')
            fi
            if [[ "$type" == "text_to_embedding" ]]; then
                INSTALL_EMBEDDING=true
            fi
            if [[ "$type" == "text_to_decision" ]]; then
                INSTALL_DECISION=true
            fi
            if [[ "$type" == "camera_relay" ]]; then
                INSTALL_CAMERAS=true
            fi
        done < <(echo "$host_config" | jq -c '.node.services // [] | .[]')

        while IFS= read -r item; do
            [[ -z "$item" ]] && continue
            type=$(echo "$item" | jq -r '.type')
            name=$(echo "$item" | jq -r '.name')
            if [[ "$type" == "text_to_image" || "$name" == "image_gen" ]]; then
                INSTALL_IMAGE_GEN=true
            fi
            if [[ "$type" == "text_to_speech" || "$name" == "tts" ]]; then
                INSTALL_TTS=true
            fi
            if [[ "$type" == "speech_to_text" || "$name" == "stt" ]]; then
                INSTALL_STT=true
            fi
            if [[ "$type" == "text_to_embedding" ]]; then
                INSTALL_EMBEDDING=true
            fi
            if [[ "$type" == "text_to_decision" ]]; then
                INSTALL_DECISION=true
            fi
            if [[ "$type" == "camera_relay" ]]; then
                INSTALL_CAMERAS=true
            fi
        done < <(echo "$host_config" | jq -c '.node.modules // [] | .[]')
    fi

    HOST_MODELS_DIR=$(echo "$host_config" | jq -r '.models_dir // empty')
    HOST_MODELS_DIR="${HOST_MODELS_DIR:-$HOST_MODELS_DIR_DEFAULT}"
}

write_default_env() {
    set_env_value HUB_HOST "rueckgrat.hub"
    set_env_value HUB_ADDR "127.0.0.1"

    set_env_value HOST_MODELS_DIR "$HOST_MODELS_DIR_DEFAULT"

    set_env_value LLAMA_SERVER_PORT "$LLAMA_SERVER_PORT_DEFAULT"
    set_env_value LLAMA_SERVER_BACKEND "$LLAMA_SERVER_BACKEND_DEFAULT"

    set_env_value HUB_PORT "$HUB_PORT_DEFAULT"
    set_env_value NODE_PORT "$NODE_PORT_DEFAULT"
}

# deploy_components - Local component installer
# Usage: deploy_components "hub,node,llama"
# Args:
#   $1 - host configuration string
deploy_components() {
    local host_config="$1"

    print_section
    echo "deploy components..."
    
    echo "reading config $(echo "$host_config" | jq -c 'if .cloudflared.token then .cloudflared.token = "******" else . end
                                                     | if .hub.secret_key then .hub.secret_key = "******" else . end
                                                     | if .node.hf_token then .node.hf_token = "******" else . end')"
    REGISTRY_JSON="$(pwd)/rueckgrat/node/data/registry.json"
    [[ -f "$REGISTRY_JSON" ]] || { echo "❌ Error: registry file missing at $REGISTRY_JSON"; exit 1; }

    parse_host_config "$host_config"

    # pretend to be in build dir
    CURRENT_DIR=$(pwd)
    WORKING_DIR=$CURRENT_DIR
    CHAT_DIR="$WORKING_DIR/rueckgrat/chat"
    CADDY_DIR="$WORKING_DIR/rueckgrat/caddy"
    CADDY_KEY="$CADDY_DIR/rueckgrat-caddy.key"
    CADDY_CERT="$CADDY_DIR/rueckgrat-caddy.cert"

    if $INSTALL_CLOUDFLARED; then
        install_dependencies curl
        install_docker
        check_docker_group
        deploy_cloudflared
        return
    fi

    write_default_env    

    if $INSTALL_HUB || $INSTALL_NODE; then
        install_dependencies curl
        install_docker
    fi

    check_docker_group
    volume_cleanup
    gen_caddy_cert
    prep_data_dirs

    echo "deploy..."

    if $INSTALL_HUB; then
        install_gvisor
        deploy_hub
    fi

    if $INSTALL_NODE; then
        if [[ "$INSTALL_IMAGE_GEN" == true || "$INSTALL_TTS" == true || "$INSTALL_STT" == true || "$INSTALL_DECISION" == true || "$INSTALL_LLAMA" == true || "$INSTALL_INSTRUCT" == true ]]; then
            install_nvidia_toolkit
        fi

        deploy_node
        install_models

        if $INSTALL_LLAMA; then
            deploy_llama $INSTALL_LLAMA_MODEL
        fi

        if $INSTALL_INSTRUCT; then
            deploy_instruct "$INSTALL_INSTRUCT_MODEL"
        fi
    fi

    if $INSTALL_CHAT; then
        deploy_chat_native
    fi

    if $INSTALL_SURVEILLANCE; then
        deploy_surveillance_native
    fi
}

# is_local_host - true if the address points at this machine
# Usage: is_local_host <addr>
is_local_host() {
    local addr="${1#*@}"   # strip user@
    [[ "$addr" == "localhost" || "$addr" == 127.* || "$addr" == "::1" ]] && return 0
    [[ "$addr" == "$(hostname)" || "$addr" == "$(hostname -f 2>/dev/null)" ]] && return 0
    local ip
    for ip in $(hostname -I 2>/dev/null); do
        [[ "$addr" == "$ip" ]] && return 0
    done
    return 1
}

remove_line_breaks() {
    echo -n "${1//$'\n'$'\r'/}"
}

# sync_host - copy the workspace to a host (nothing to do for an --in-place host)
# Usage: sync_host <host config> [progress, e.g. "(1 of 4)"]
sync_host() {
    local host_config="$1" progress="${2:-}" host_addr
    host_addr=$(echo "$host_config" | jq -r '.addr')

    if $IN_PLACE && is_local_host "$host_addr"; then
        [[ -n "$progress" ]] && echo "🏠 $host_addr installs in place, nothing to copy $progress"
        return 0
    fi

    install_dependencies rsync

    print_section
    echo "🌐 Preparing installation on $host_addr $progress"

    ssh_open_master "$host_addr" || { echo "❌ Error: failed to connect with $host_addr"; return 1; }

    # rsync must exist on both ends of the copy, so check the target before using it
    # (jq is installed by the target's own installer at the start of main)
    if ! ssh "${SSH_OPTS[@]}" "$host_addr" 'command -v rsync >/dev/null'; then
        echo "❌ Error: rsync missing on $host_addr - install it there first (e.g. sudo apt install rsync)"
        return 1
    fi

    if $CLEAN_BUILD; then
        echo "Clean destination..."
        # -t: sudo on the host asks for the password itself, if it needs one
        ssh "${SSH_OPTS[@]}" -t "$host_addr" "sudo rm -rf $REMOTE_DIR/*"
    fi

    echo "Copy data..."
    rsync -az --checksum -e "ssh ${SSH_OPTS[*]}" --exclude='.git' --exclude='logs' --exclude='.venv' ./ "$host_addr:$REMOTE_DIR/" || {
        echo "❌ Error: rsync failed for $host_addr"
        return 1
    }
}

# install_host - run the installer for one host config on that host (or here, --in-place), after sync_host
# Usage: install_host <host config> [-t]
# Args:
#   $2 - -t: a terminal on the host, so sudo there could ask for a password (not for parallel installs)
install_host() {
    local host_config="$1" tty="${2:-}" host_addr clean_config args
    host_addr=$(echo "$host_config" | jq -r '.addr')
    clean_config=$(remove_line_breaks "$host_config")
    args="$([[ $CLEAN_BUILD == true ]] && echo -f) $([[ $VERBOSE == true ]] && echo -v) $([[ $YES == true ]] && echo -y) -u $SUDO_USER"

    if $IN_PLACE && is_local_host "$host_addr"; then
        echo "🏠 Installing $host_addr in place ($(pwd))"
        ./install.sh --local-config "$clean_config" $args
        return
    fi

    echo "🌐 Installing $host_addr"
    ssh_opts "$host_addr"
    ssh "${SSH_OPTS[@]}" $tty "$host_addr" "
        set -euo pipefail
        cd $REMOTE_DIR
        chmod +x install.sh
        ./install.sh --local-config '$clean_config' $args
    "
}

# deploy_components_remote - copy the workspace to one host and install there, with live output
# Usage: deploy_components_remote <host config>
deploy_components_remote() {
    local host_config="$1" host_addr
    host_addr=$(echo "$host_config" | jq -r '.addr')
    sync_host "$host_config" || return 1
    print_section
    install_host "$host_config" -t || echo "❌ Error: Installation failed on $host_addr"
}

# deploy_on_hosts - install all hosts of the config at the same time
# First the copies, one after the other (an --in-place install writes into the folder they are made from),
# then every host installs in the background into logs/install-<host>.log. Hosts don't need each other
# during the install, the hub and the nodes only get each other's addresses from the config.
# Usage: deploy_on_hosts
deploy_on_hosts() {
    local configs=() addrs=() logs=() failed=() i n total pid rc
    local -A index=()   # background job pid -> host
    local start=$SECONDS

    if ! jq -e '[.hosts[].addr] | length == (unique | length)' "$CONFIG_FILE" >/dev/null; then
        echo "❌ Error: a host is in the config twice, put all of its components into one entry"
        exit 1
    fi

    mapfile -t configs < <(jq -c '.hosts[]' "$CONFIG_FILE")
    total=${#configs[@]}
    for i in "${!configs[@]}"; do
        addrs[i]=$(echo "${configs[i]}" | jq -r '.addr')
        sync_host "${configs[i]}" "($((i + 1)) of $total)" || { echo "❌ Error: ${addrs[i]} not installed"; failed+=("${addrs[i]}"); unset 'configs[i]'; }
    done

    print_section
    mkdir -p logs
    n=0
    for i in "${!configs[@]}"; do
        logs[i]="logs/install-${addrs[i]//[@:]/_}.log"
        install_host "${configs[i]}" > "${logs[i]}" 2>&1 < /dev/null &
        index[$!]=$i
        n=$((n + 1))
        echo "🚀 ${addrs[i]} installing ($n of ${#configs[@]}), follow with: tail -f ${logs[i]}"
    done

    # report each host as it finishes, not in config order
    n=0
    while (( ${#index[@]} )); do
        rc=0
        wait -n -p pid "${!index[@]}" || rc=$?
        i=${index[$pid]}
        unset "index[$pid]"
        n=$((n + 1))
        if (( rc == 0 )); then
            echo "✅ ${addrs[i]} done ($n of ${#configs[@]} finished, $(( (SECONDS - start) / 60 )) min)"
        else
            failed+=("${addrs[i]}")
            echo "❌ Error: installation failed on ${addrs[i]} ($n of ${#configs[@]} finished), end of ${logs[i]}:"
            tail -n 20 "${logs[i]}" | sed 's/^/   /'
        fi
    done

    print_section
    echo "📋 $((total - ${#failed[@]})) of $total hosts installed in $(( (SECONDS - start) / 60 )) min${failed[*]:+, failed: ${failed[*]}}"
    (( ${#failed[@]} == 0 ))
}

# deploy_cloudflare_node - Deploy the Cloudflare node saved in the config by setup
# (no questions here). Token comes only from the config
# Usage: deploy_cloudflare_node
deploy_cloudflare_node() {
    jq -e '.cloudflare.enabled == true' "$CONFIG_FILE" >/dev/null 2>&1 || return 0

    local cf_addr hub_addr hub_port token cf_config
    cf_addr=$(jq -r '.cloudflare.addr // empty' "$CONFIG_FILE")
    hub_addr=$(jq -r '.cloudflare.hub_addr // empty' "$CONFIG_FILE")
    hub_port=$(jq -r '.cloudflare.hub_port // empty' "$CONFIG_FILE")
    hub_port="${hub_port:-$HUB_PORT_DEFAULT}"

    token=$(jq -r '.cloudflare.token // empty' "$CONFIG_FILE")

    print_section
    if [[ -z "$cf_addr" || -z "$token" ]]; then
        echo "⚠️ Warning: Cloudflare node in config but no IP or token, no tunnel"
        return 0
    fi
    echo "   cloudflare   $cf_addr -> hub $hub_addr:$hub_port"

    # the token travels inside this one-host config, like ports do for nodes
    cf_config=$(jq -nc --arg addr "$cf_addr" --arg hub_addr "$hub_addr" --arg hub_port "$hub_port" --arg token "$token" \
        '{addr: $addr, cloudflared: {hub_addr: $hub_addr, hub_port: ($hub_port | tonumber), token: $token}}')

    # never wipe here: the Cloudflare node may be a machine that also runs the hub or a node
    CLEAN_BUILD=false deploy_components_remote "$cf_config"

    echo ""
    echo "💡 In Cloudflare Zero Trust, set the tunnel's public hostname service to:"
    echo "   http://rueckgrat.hub:$hub_port"
}

# usage - Display help message and exit
# Prints command-line options and usage for the installer script.
# Usage: usage
# No arguments
usage() {
    echo "Rückgrat ver $RUECKGRAT_VERSION"
    echo ""
    echo "Usage: $0 [OPTIONS]"
    echo "Options:"
    echo "  --config | -c          FILE         Load hosts & components from config file"
    echo "  --key                  FILE         Path to caddy private key file"
    echo "  --cert                 FILE         Path to caddy certificate file"
    echo "  --fresh | -f                        Perform clean build/install (remove previous)"
    echo "  --verbose | -v                      Enable verbose output"
    echo "  --yes | -y                          Non interactive where possible"
    echo "  --host-config | -hc    STRING       partial config for just one host"    
    echo "  --sync | -s                         Dev mode: rsync local tree to remote hosts only"
    echo "  --in-place                          Install in the current directory when the target is this host"
    echo "  --no-scan                           Don't search the LAN for target hosts, only type them in"
    echo "  --apk | -a                          Only build the Android APK of the chat client, then exit"
    echo "  --linux-packages | -l  [APP]        Only build the Linux packages of the chat (default) or surveillance client"
    echo "                                      (deb, rpm, Arch, tar.gz, AppImage), then exit"
    echo "  --user | -u            USER         Sudo username"
    echo "  --info | -i                         Print system info"
    echo "  --help | -h                         Show this help"
    echo ""
    echo "Expert:"
    echo "  --local-config | -lc   STRING       works like host-config but it assumes that the script"
    echo "                                      was executed already on the correct machine"
    echo ""    
}

info() {
    print_header "System Info"
    print_section
}

# get_sudo_user - makes sure we know the sudo user and that sudo works on this machine for the whole run
# (see sudo_prepare). the installer never handles a password: sudo asks for it itself
# Usage: get_sudo_user
# No arguments
get_sudo_user() {
    if [[ -z "$SUDO_USER" ]]; then
        read_tty "Enter sudo username ($(whoami)): " "$(whoami)" $YES
        SUDO_USER="$REPLY"
    fi
    # --local-config is started by the installer on another machine, that one prepared sudo here already
    if [[ -n "$LOCAL_CONFIG" ]] && sudo -n true 2>/dev/null; then
        return 0
    fi
    sudo_prepare local
}

readonly SUDO_DROPIN=/etc/sudoers.d/rueckgrat-install

# SUDO_PREPARE_CMD - shell code sudo_prepare runs on a host (here or over ssh). Exit codes:
#   0 - SUDO_DROPIN added now, or left over from a crashed run: remove it at the end
#   3 - sudo needs no password there anyway, nothing changed
#   other - no sudo rights
# the file is written under a name with a dot (sudo ignores those), checked with visudo, then renamed
read -r -d '' SUDO_PREPARE_CMD <<'EOF' || true
f=/etc/sudoers.d/rueckgrat-install
if sudo -n true 2>/dev/null; then
    sudo -n test -f "$f" || exit 3
    echo "🔐 $(uname -n): $f is left over from an earlier run, it gets removed at the end"
    exit 0
fi
echo "🔐 $(uname -n): sudo password for $(id -un), asked only once for the whole install"
sudo sh -c '
    t=$(mktemp "$1/.rueckgrat-install.XXXXXX") || exit 1
    printf "# added by the Rueckgrat installer on %s, removed again when the install ends\n%s ALL=(ALL) NOPASSWD: ALL\n" "$(date "+%F %T")" "$2" > "$t" &&
        chmod 0440 "$t" && visudo -cf "$t" >/dev/null && mv "$t" "$1/rueckgrat-install" || { rm -f "$t"; exit 1; }
' sh /etc/sudoers.d "$(id -un)" || exit 1
sudo -n true 2>/dev/null || echo "⚠️ Warning: $(uname -n): sudo still asks for a password, another sudoers rule wins over $f"
EOF

# sudo_prepare - ask for the sudo password at most once per machine, at the start. if sudo there needs a password,
# one sudo prompt adds SUDO_DROPIN (sudo without password for this user) and sudo_cleanup removes it on exit.
# a sudo -v keepalive can't do this: sudo remembers the password per terminal, and every ssh -t gets a new one
# Usage: sudo_prepare local|<host>   (for a host, call ssh_open_master first)
sudo_prepare() {
    local host="$1" rc=0
    [[ " ${SUDO_CHECKED[*]:-} " == *" $host "* ]] && return 0
    SUDO_CHECKED+=("$host")
    if [[ "$host" == local ]]; then
        sh -c "$SUDO_PREPARE_CMD" || rc=$?
    else
        ssh "${SSH_OPTS[@]}" -t "$host" "$SUDO_PREPARE_CMD" || rc=$?
    fi
    case $rc in
        0) SUDO_GRANTED+=("$host") ;;
        3) ;;
        *) echo "❌ Error: $SUDO_USER needs sudo rights on $host"; exit 1 ;;
    esac
}

# sudo_prepare_hosts - sudo_prepare for every machine in the plan, so all password prompts come right at the start
# (a machine installed --in-place is this machine, get_sudo_user did it already)
# Usage: sudo_prepare_hosts <host>...
sudo_prepare_hosts() {
    local host_addr
    for host_addr in "$@"; do
        if $IN_PLACE && is_local_host "$host_addr"; then
            continue
        fi
        ssh_open_master "$host_addr" || { echo "❌ Error: failed to connect with $host_addr"; exit 1; }
        sudo_prepare "$host_addr"
    done
}

# sudo_cleanup - remove SUDO_DROPIN from every machine sudo_prepare added it to (EXIT trap).
# needs no password: the file itself still allows sudo without one. if sudo already asks for a password again,
# the file is gone (e.g. this machine was also in the host list and is cleaned up already)
sudo_cleanup() {
    local host ok cmd="! sudo -n true 2>/dev/null || sudo -n rm -f $SUDO_DROPIN"
    for host in "${SUDO_GRANTED[@]:-}"; do
        [[ -n "$host" ]] || continue
        ok=true
        if [[ "$host" == local ]]; then
            sh -c "$cmd" || ok=false
        else
            ssh_opts "$host"
            ssh "${SSH_OPTS[@]}" "$host" "$cmd" || ok=false
        fi
        if $ok; then
            echo "🔐 $host: sudo without password removed again"
        else
            echo "⚠️ Warning: could not remove $SUDO_DROPIN on $host, please run there: sudo rm $SUDO_DROPIN"
        fi
    done
    SUDO_GRANTED=()
}

# on_exit - EXIT trap: remove the temporary sudo rule, then close the ssh connections
on_exit() {
    # parallel host installs still running (Ctrl-C): stop them before their sudo rule and ssh connection go
    local pid
    for pid in $(jobs -pr); do
        pkill -P "$pid" 2>/dev/null || true    # the ssh or the in-place installer running in that job
        kill "$pid" 2>/dev/null || true
    done
    wait 2>/dev/null || true
    sudo_cleanup
    close_ssh_masters
}

# ssh_opts - set SSH_OPTS for a host (shared connection, user, host key check)
# Usage: ssh_opts <host>
ssh_opts() {
    local control="/tmp/deploy-$SUDO_USER-$(echo "$1" | tr '@:' '__')"
    SSH_OPTS=( -o ControlMaster=auto -o ControlPersist=5m -o ControlPath="$control"
               -o User="$SUDO_USER" -o StrictHostKeyChecking=accept-new -o ConnectTimeout=15 )
}

# ssh_open_master - one authenticated ssh connection per host, every later ssh/rsync to it reuses it (ControlMaster)
# Order: your ssh key (BatchMode, no password) -> otherwise ssh asks for the password itself on the terminal;
# without -y you can first install your key there with ssh-copy-id. the installer never sees a password
# Host keys: StrictHostKeyChecking=accept-new in your normal ~/.ssh/known_hosts, a new host is pinned on first
# connect, a changed key is refused
# Usage: ssh_open_master <host>
# Sets: SSH_OPTS (for ssh and rsync -e)
ssh_open_master() {
    local host_addr="$1"
    ssh_opts "$host_addr"
    SSH_MASTERS+=("$host_addr")

    ssh -O check "${SSH_OPTS[@]}" "$host_addr" >/dev/null 2>&1 && return 0

    # stderr to a file, not $(...): the master stays in the background and would keep the pipe open
    local errf
    errf=$(mktemp)
    if ssh "${SSH_OPTS[@]}" -o BatchMode=yes -Nf "$host_addr" 2>"$errf"; then
        rm -f "$errf"
        echo "🔑 $host_addr: ssh key"
        return 0
    fi
    if grep -q "HOST IDENTIFICATION HAS CHANGED\|Host key verification failed" "$errf"; then
        cat "$errf" >&2
        rm -f "$errf"
        echo "❌ Error: the host key of $host_addr changed. If that is expected (reinstalled machine): ssh-keygen -R $host_addr" >&2
        return 1
    fi
    rm -f "$errf"

    echo "🔑 $host_addr: your ssh key doesn't work there"
    if [[ "${YES:-false}" != true ]]; then
        read_tty "   [k] install your ssh key there (asks for the password once), [p] type the password this time (K/p): " "k"
        if [[ "$REPLY" =~ ^[Kk]$ ]]; then
            ensure_ssh_key || return 1
            ssh-copy-id -o User="$SUDO_USER" -o StrictHostKeyChecking=accept-new "$host_addr" || return 1
            ssh "${SSH_OPTS[@]}" -o BatchMode=yes -Nf "$host_addr" && { echo "🔑 $host_addr: ssh key installed"; return 0; }
            echo "❌ Error: the key still doesn't work on $host_addr" >&2
            return 1
        fi
    fi
    # ssh asks for the password itself (also with -y)
    ssh "${SSH_OPTS[@]}" -Nf "$host_addr"
}

# ensure_ssh_key - make sure there is a key for ssh-copy-id, creates ~/.ssh/id_ed25519 if there is none
# (ssh-keygen asks for an optional passphrase)
ensure_ssh_key() {
    local key
    for key in ~/.ssh/id_ed25519.pub ~/.ssh/id_ecdsa.pub ~/.ssh/id_rsa.pub; do
        [[ -f "$key" ]] && return 0
    done
    echo "🔑 no ssh key yet, creating ~/.ssh/id_ed25519"
    mkdir -p ~/.ssh && chmod 700 ~/.ssh
    ssh-keygen -t ed25519 -f ~/.ssh/id_ed25519 </dev/tty
}

# close_ssh_masters - close the ssh connections opened by ssh_open_master (EXIT trap)
close_ssh_masters() {
    local host_addr control
    for host_addr in "${SSH_MASTERS[@]:-}"; do
        [[ -n "$host_addr" ]] || continue
        control="/tmp/deploy-$SUDO_USER-$(echo "$host_addr" | tr '@:' '__')"
        ssh -O exit -o ControlPath="$control" "$host_addr" >/dev/null 2>&1 || true
    done
}

# resolve_config_file checks if config file already exists
resolve_config_file() {
    CONFIG_FILE=$WORKING_DIR/rueckgrat/config/infrastructure.json
    [[ -f "$CONFIG_FILE" ]] || { echo "❌ Error: config file not found: $CONFIG_FILE. Try run install regularily first before using sync."; exit 1; }
}

# rsync_to_host - Copy current workspace to a remote host (no install)
rsync_to_host() {
    local host_addr="$1"
    local remote_dir="Rueckgrat-install"
    ssh_open_master "$host_addr" || { echo "❌ Error: failed to connect with $host_addr"; return 1; }

    echo "Copying files to $host_addr..."
    rsync -az --checksum -e "ssh ${SSH_OPTS[*]}" \
        --exclude='.git' --exclude='logs' --exclude='build/' \
        ./ "$host_addr:$remote_dir/" || {
        echo "❌ Error: rsync failed for $host_addr"
        return 1
    }
    echo "✅ Synced to $host_addr:~/$remote_dir/"
}

sync_on_hosts() {
    install_dependencies rsync jq

    while IFS= read -r host_config; do
        host_addr=$(echo "$host_config" | jq -r '.addr')
        print_section
        echo "🔄 Syncing to $host_addr"
        rsync_to_host "$host_addr"
    done < <(jq -c '.hosts[]' "$CONFIG_FILE")
}

readonly CONTAINER_MODELS_DIR="/models"
readonly REMOTE_DIR="Rueckgrat-install"        # where the installer copies itself to on every host
readonly SURVEILLANCE_HUB_HOST_DEFAULT="rueckgrat.hub"   # the name the hub's certificate is made for
readonly SURVEILLANCE_HUB_PORT_DEFAULT=443                # caddy
readonly COMPOSE_RESET_MIN="2.24"                  # docker compose that knows "!reset" (compose.cameras.yml)
readonly HUB_PORT_DEFAULT=14223
readonly SIGNUP_MODE_DEFAULT="invite"                # open: anyone can sign up, invite: signup needs an invite token
readonly NODE_PORT_DEFAULT=7346
readonly NODE_START_WAIT_SECONDS=3600             # how long the installer waits for the node (it loads its modules before it answers)
readonly HUB_MAINTENANCE_START_DEFAULT="02:00"   # nightly maintenance window, each user's local time
readonly HUB_MAINTENANCE_END_DEFAULT="05:00"
readonly HUB_MAINTENANCE_BATCH_DEFAULT=50        # items per task and user and night
readonly HUB_MAINTENANCE_INTERVAL_DEFAULT=15     # minutes between daytime runs, 0 = off
readonly HUB_MAINTENANCE_SMALL_BATCH_DEFAULT=10  # items per task and user and daytime run
readonly HUB_TASKS_MAX_DEFAULT=20                # open tasks per user (#170 task tool)
readonly HUB_TASKS_MIN_INTERVAL_DEFAULT=15       # minutes, the shortest repeat of a task
readonly STT_WORKERS_DEFAULT=4                   # parallel speech to text transcriptions
readonly HOST_MODELS_DIR_DEFAULT="/var/lib/Rueckgrat/models"
readonly HUB_FILE_SHARE_DEFAULT="none"            # the AI's files as a network drive: none, webdav or smb
readonly HUB_SMB_PORT_DEFAULT=445                  # the smb service's port on the hub's machine (in its container always 445)
readonly HUB_FILE_SHARE_EXCLUDE_DEFAULT=".venv,venv,__pycache__,node_modules,.mypy_cache,.pytest_cache,.ruff_cache,.tox,.nox,.gradle,.cache"   # names (any depth) the file share leaves out: machine-local

readonly LLAMA_SERVER_MAX_CONTEXT_DEFAULT=4096
readonly LLAMA_SERVER_GPU_LAYERS_DEFAULT=-1       # -1 means all layers run on GPU
readonly LLAMA_SERVER_PORT_DEFAULT=8080
readonly LLAMA_SERVER_FLASH_ATTN_DEFAULT="on"
readonly LLAMA_SERVER_TEMP_DEFAULT=0.7
readonly LLAMA_SERVER_N_PARALLEL_DEFAULT=2
readonly LLAMA_SERVER_BACKEND_DEFAULT=rocm        # llama-server backend ie. rocm, cuda, intel

# the optional instruct LLM (text_to_instruct): a second, small llama-server next to the main one (gpu layers, flash attention
# and the backend are the main one's)
readonly INSTRUCT_SERVER_PORT_DEFAULT=8081        # 8080 is the main llama-server's
readonly INSTRUCT_SERVER_MODEL_DEFAULT="Qwen3-4B-Instruct-2507-Q4_K_M"
readonly INSTRUCT_SERVER_MAX_CONTEXT_DEFAULT=16384
readonly INSTRUCT_SERVER_TEMP_DEFAULT=0.0
readonly INSTRUCT_SERVER_N_PARALLEL_DEFAULT=2
readonly INSTRUCT_SERVER_EXTRA_ARGS_DEFAULT="--cache-type-k q8_0 --cache-type-v q8_0"

main() {   
    export DOCKER_BUILDKIT=1
    export COMPOSE_DOCKER_CLI_BUILD=1

    get_info
    
    CONFIG_FILE=""
    VERBOSE=false
    DOCKER_QUIET_BUILD="--quiet"
    CLEAN_BUILD=false
    HOST_CONFIG=""
    LOCAL_CONFIG=""
    KEY_FILE=""
    CERT_FILE=""
    YES=false
    SUDO_USER="$(whoami)"
    SSH_MASTERS=()
    SUDO_CHECKED=()
    SUDO_GRANTED=()
    NO_CACHE=""
    SYNC_ONLY=false
    IN_PLACE=false
    NO_SCAN=false
    APK_ONLY=false
    LINUX_PACKAGES_ONLY=false
    LINUX_PACKAGES_APP=chat
    HOST_MODELS_DIR=$HOST_MODELS_DIR_DEFAULT
    NODE_PORT=$NODE_PORT_DEFAULT
    HUB_PORT=$HUB_PORT_DEFAULT
    LLAMA_SERVER_PORT=$LLAMA_SERVER_PORT_DEFAULT

    # cleanup also on errors and Ctrl-C
    trap on_exit EXIT
    trap 'exit 130' INT TERM HUP

    while [[ $# -gt 0 ]]; do
        case $1 in
            --config|-c)
                if [[ -z "${2:-}" ]]; then
                    echo "❌ Error: --config requires a filename"
                    exit 1
                fi
                CONFIG_FILE="$2"
                shift 2
                ;;
            --host-config|-hc)
                if [[ -z "${2:-}" ]]; then
                    echo "❌ Error: --host-config requires config string for one host"
                    exit 1
                fi
                HOST_CONFIG="$2"
                YES=true
                shift 2
                ;;
            --local-config|-lc) # don't use --local-config manually unless you know what you are doing
                if [[ -z "${2:-}" ]]; then
                    echo "❌ Error: --local-config requires config string for one host"
                    exit 1
                fi
                LOCAL_CONFIG="$2"
                YES=true
                shift 2
                ;;                
            --key)
                if [[ -z "${2:-}" ]]; then
                    echo "❌ Error: --key requires a filename"
                    exit 1
                fi
                KEY_FILE="$2"
                shift 2
                ;;
            --cert)
                if [[ -z "${2:-}" ]]; then
                    echo "❌ Error: --cert requires a filename"
                    exit 1
                fi
                CERT_FILE="$2"
                shift 2
                ;;        
            -u|--user)
                if [[ -z "${2:-}" ]]; then
                    echo "❌ Error: --user requires a username"
                    exit 1
                fi
                SUDO_USER="$2"
                shift 2
                ;;
            -v|--verbose) VERBOSE=true; DOCKER_QUIET_BUILD=""; shift ;;
            -f|--fresh) CLEAN_BUILD=true; NO_CACHE="--no-cache"; shift ;;
            -s|--sync) SYNC_ONLY=true; shift ;;
            --in-place) IN_PLACE=true; shift ;;
            --no-scan) NO_SCAN=true; shift ;;
            -a|--apk) APK_ONLY=true; shift ;;
            -l|--linux-packages)
                LINUX_PACKAGES_ONLY=true
                if [[ "${2:-}" == chat || "${2:-}" == surveillance ]]; then LINUX_PACKAGES_APP="$2"; shift; fi
                shift
                ;;
            -y|--yes) YES=true; shift ;;
            -h|--help) usage; exit 0 ;;
            -i|--info) info; exit 0 ;;
            *) echo "Unknown option: $1"; exit 1 ;;
        esac
    done

    # APK only: needs no config and no jq, so it runs before the jq install
    if $APK_ONLY; then
        print_header "📱 Rückgrat Chat APK"
        WORKING_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
        [[ -d "$WORKING_DIR/rueckgrat/chat" ]] || { echo "❌ Error: no rueckgrat/chat in $WORKING_DIR"; exit 1; }
        build_chat_apk true || exit 1
        print_section
        exit 0
    fi

    # Linux packages only: same as the apk, no config and no jq
    if $LINUX_PACKAGES_ONLY; then
        print_header "🐧 Rückgrat ${LINUX_PACKAGES_APP^} Linux Packages"
        WORKING_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
        [[ -d "$WORKING_DIR/rueckgrat/$LINUX_PACKAGES_APP" ]] || { echo "❌ Error: no rueckgrat/$LINUX_PACKAGES_APP in $WORKING_DIR"; exit 1; }
        build_linux_packages "$LINUX_PACKAGES_APP" || exit 1
        print_section
        exit 0
    fi

    if ! command -v jq &> /dev/null; then
        get_sudo_user
        install_dependencies jq
    fi

    if $SYNC_ONLY; then
        print_header "🔄 Rückgrat Sync"
    
        get_sudo_user

        setup_repository

        resolve_config_file
        
        sync_on_hosts
        echo "Sync done."
        print_section
        return
    fi        
  
    if [[ -n "$LOCAL_CONFIG" ]]; then
        print_header "🌐 Rückgrat Installer ($HOSTNAME - $HOST_ADDR)"
        get_sudo_user
        deploy_components "$LOCAL_CONFIG"
    elif [[ -n "$HOST_CONFIG" ]]; then
        REMOTE_ADDR=$(echo "$HOST_CONFIG" | jq -r '.addr')
        echo "$HOST_ADDR $REMOTE_ADDR"
        if [ $HOST_ADDR == $REMOTE_ADDR ]; then
            print_header "🏠 Rückgrat Installer ($HOSTNAME - $HOST_ADDR)"
            get_sudo_user
            deploy_components "$HOST_CONFIG"
        else
            print_header "🚀 Rückgrat Installer"
            get_sudo_user
            sudo_prepare_hosts "$REMOTE_ADDR"
            deploy_components_remote "$HOST_CONFIG"
        fi
    else
        print_header "🚀 Rückgrat Installer"

        get_sudo_user

        setup_repository

        gen_caddy_cert

        setup
        confirm_install_configuration

        # every sudo password prompt now, then the install runs without you
        sudo_prepare_hosts $(jq -r '.hosts[].addr, (if .cloudflare.enabled == true then .cloudflare.addr // empty else empty end)' "$CONFIG_FILE")

        deploy_on_hosts || echo "⚠️ Warning: not every host was installed, see above"

        deploy_cloudflare_node

        build_chat_apk || true

        echo "All done! Enjoy Rueckgrat ✨"
        echo "follow live logs of all services in this compose project: cd rueckgrat && docker compose logs -f"
        print_section
    fi
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
    main "$@"
fi