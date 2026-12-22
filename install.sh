#!/bin/bash
# ===============================================
# Rueckgrat Linux Universal Installer
# Supports: Debian/Ubuntu, Fedora/RHEL, Arch, openSUSE, etc.
# ===============================================

set -euo pipefail

trap 'echo "❌ Error: Error on line $LINENO"' ERR

PARAMETERS=$@

declare -A SMB_CONFLICT_OK=()   # <hub addr>:<smb port> the setup continues with although something else holds it

# ===============================================
# gum style for every line the installer prints: echo is a function, so all echo output goes through ui_style_line.
# Only output to the installer's own stdout is styled; pipes, files and $(...) get the plain text (UI_STDOUT is
# that stdout). Without gum, or for lines that already move the cursor or carry colours, echo stays as it is
# ===============================================
exec {UI_STDOUT}>&1
GUM_UI=false

echo() {
    local text
    if [[ -z "${GUM:-}" || ! /dev/fd/1 -ef /dev/fd/${UI_STDOUT:-1} ]]; then
        builtin echo "$@"
        return
    fi
    text=$(builtin echo "$@")
    if [[ "$text" == *$'\e'* || "$text" == *$'\r'* ]]; then
        builtin echo "$@"
        return
    fi
    ui_style_lines "$text" "$@"
}

# ui_dim_lines - other programs' messages (e.g. ssh's "Shared connection closed"): gray, as a step under a heading
# Usage: <command> 2> >(ui_dim_lines >&2)
ui_dim_lines() {
    local line
    while IFS= read -r line; do
        if [[ -n "${GUM:-}" ]]; then printf '    \e[38;5;%sm%s\e[0m\n' "$UI_MUTED" "${line%$'\r'}"; else builtin echo "$line"; fi
    done
}

# ui_style_lines - the text of one echo, line by line in the gum style. echo's options are kept for empty output
ui_style_lines() {
    local text="$1" line
    shift
    if [[ -z "$text" ]]; then
        builtin echo "$@"
        return
    fi
    while IFS= read -r line; do
        ui_style_line "$line"
    done <<< "$text"
}

# ui_style_line - one line in the gum style: errors and warnings coloured, "label   value" with a muted label,
# a line ending in "..." as a section "Title ..." with coloured dots, the other status lines without their emoji
ui_style_line() {
    local line="$1" indent text label
    if [[ -z "$line" ]]; then
        builtin echo
        return
    fi
    indent="${line%%[! ]*}"
    text="${line#"$indent"}"
    # everything starts at two spaces, an indented line (a step under a heading) at four
    if [[ -n "$indent" ]]; then indent="    "; else indent="  "; fi
    case "$text" in
        "❌"*)
            "$GUM" style --padding "0 0 0 ${#indent}" --foreground "$UI_WARN" --bold "$text" ;;
        "⚠️"*)
            "$GUM" style --padding "0 0 0 ${#indent}" --foreground "$UI_WARN" "$text" ;;
        *...)
            # only a line of its own is a section, an indented progress line stays a line
            if [[ -n "${line%%[! ]*}" ]]; then
                "$GUM" style --padding "0 0 0 ${#indent}" "$text"
                return
            fi
            text="${text%...}"
            text="${text% }"
            builtin echo
            "$GUM" style --padding "0 0 0 2" "$("$GUM" style --bold "$text") $("$GUM" style --foreground "$UI_ACCENT" "...")"
            builtin echo ;;
        *)
            # keep the spaces between label and value, so aligned "label  value" lines stay aligned
            if [[ "$text" =~ ^([^[:space:]]+([[:space:]][^[:space:]]+)*)([[:space:]][[:space:]]+)(.*)$ ]]; then
                label="${BASH_REMATCH[1]}"
                "$GUM" style --padding "0 0 0 2" "$("$GUM" style --foreground "$UI_MUTED" "$label")${BASH_REMATCH[3]}${BASH_REMATCH[4]}"
            else
                "$GUM" style --padding "0 0 0 ${#indent}" "$text"
            fi ;;
    esac
}

# print_header - Print centered bold header with top/bottom lines
# Usage: print_header "Title text"
# Args:
#   $1 - Header text
print_header() {
    local text="$1"
    echo ""
    if [[ -n "${GUM:-}" ]]; then
        ui_banner "$text" "" "$(print_info_block)"
        return
    fi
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
    if [[ -n "${GUM:-}" ]]; then
        "$GUM" style --foreground "$UI_ACCENT" --margin "1 0 0 0" "$(printf '─%.0s' $(seq "$width"))"
        return
    fi
    printf '\033[36m%*s\033[0m\n' "$width" '' | tr ' ' '_'
    echo ""
}

print_config_file_hint() {
    if [[ -n "${GUM:-}" ]]; then
        "$GUM" style --padding "0 0 0 2" "$(info_line saved "$CONFIG_FILE")"
        return
    fi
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

    detect_gpus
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

# dmi_value - a DMI string from a sysfs file, empty when the file cannot be read or only holds a firmware placeholder
# Usage: dmi_value <file>
dmi_value() {
    local value=""
    [[ -r "$1" ]] || return 0
    value=$(tr -d '\0' < "$1" | xargs) || value=""
    case "${value,,}" in
        ""|none|unknown|default\ string|not\ specified|not\ applicable|system\ manufacturer|system\ product\ name|\
        to\ be\ filled*|o.e.m.*) value="" ;;
    esac
    printf '%s' "$value"
}

# size_gb - a size in bytes as GB (GiB, as the memory is sold), whole when it is within 2 % of one, else one decimal
# Usage: size_gb <bytes>
size_gb() {
    awk -v b="$1" 'BEGIN {
        gb = b / 1073741824
        whole = int(gb + 0.5)
        if (whole > 0 && (gb - whole) ^ 2 <= (0.02 * whole) ^ 2) printf "%d", whole
        else printf "%.1f", gb
    }'
}

# detect_mainboard - MAINBOARD_INFO: board vendor and board name from DMI, without the vendor twice when the board
# name starts with it. without DMI (ARM boards) the device tree model, else "--"
# Usage: detect_mainboard
detect_mainboard() {
    local dmi="${DMI_ID_DIR:-/sys/devices/virtual/dmi/id}"
    local vendor name
    vendor=$(dmi_value "$dmi/board_vendor")
    name=$(dmi_value "$dmi/board_name")
    if [[ -n "$vendor" && -n "$name" ]]; then
        if [[ "${name,,}" == "${vendor,,}"* ]]; then MAINBOARD_INFO="$name"
        else MAINBOARD_INFO="$vendor $name"; fi
    else
        MAINBOARD_INFO="${vendor}${name}"
    fi
    if [[ -z "$MAINBOARD_INFO" && -r /proc/device-tree/model ]]; then
        MAINBOARD_INFO=$(tr -d '\0' < /proc/device-tree/model | xargs) || MAINBOARD_INFO=""
    fi
    [[ -n "$MAINBOARD_INFO" ]] || MAINBOARD_INFO="--"
}

# detect_ram - RAM_KB: the memory the kernel has (MemTotal), RAM_GIB: the same in GiB (one decimal, a whole number
# without .0), RAM_INFO: RAM_GIB with the unit, or -- when MemTotal cannot be read. lsmem is not used: its online
# memory counts in memory blocks and can be more than the installed memory (130 GiB on a 128 GiB machine)
# Usage: detect_ram
detect_ram() {
    RAM_KB=$(awk '/^MemTotal:/ {print $2; exit}' "${MEMINFO:-/proc/meminfo}" 2>/dev/null) || RAM_KB=""
    RAM_GIB=""
    RAM_INFO="--"
    [[ "$RAM_KB" =~ ^[0-9]+$ ]] || { RAM_KB=""; return 0; }
    RAM_GIB=$(awk -v kb="$RAM_KB" 'BEGIN {printf "%.1f", kb / 1048576}' | sed 's/\.0$//')
    RAM_INFO="$RAM_GIB GiB"
}

# gpu_vram_bytes - the VRAM of one PCI GPU in bytes: its driver's mem_info_vram_total (AMD, and Intel and NVIDIA with
# their kernel drivers), else nvidia-smi for that bus address. empty when unknown
# Usage: gpu_vram_bytes <pci address, e.g. 0000:03:00.0>
gpu_vram_bytes() {
    local addr="$1" bytes="" line mib
    local file="${PCI_DEVICES_DIR:-/sys/bus/pci/devices}/$addr/mem_info_vram_total"
    if [[ -r "$file" ]]; then
        bytes=$(cat "$file" 2>/dev/null) || bytes=""
    fi
    if [[ ! "$bytes" =~ ^[0-9]+$ ]] && command -v nvidia-smi >/dev/null 2>&1; then
        bytes=""
        while IFS=, read -r line mib; do
            line="${line,,}"; line="${line// /}"
            # nvidia-smi writes the domain with 8 digits (00000000:03:00.0)
            if [[ "${line: -${#addr}}" == "${addr,,}" ]]; then
                mib="${mib//[!0-9]/}"
                [[ -n "$mib" ]] && bytes=$(( mib * 1048576 ))
                break
            fi
        done < <(nvidia-smi --query-gpu=pci.bus_id,memory.total --format=csv,noheader,nounits 2>/dev/null || true)
    fi
    [[ "$bytes" =~ ^[0-9]+$ ]] && (( bytes > 0 )) && printf '%s' "$bytes"
    return 0
}

GPUS=() GPU_VRAM_BYTES=() GPU_VRAM_GB=()    # filled by detect_gpus

# detect_gpus - GPUS: the name of every display GPU (VGA, 3D or Display controller), GPU_VRAM_BYTES and GPU_VRAM_GB
# the same GPU's VRAM in bytes and GB (empty when unknown). GPU_INFO: the names in one line, as before
# Usage: detect_gpus
detect_gpus() {
    local line addr bytes
    GPUS=()
    GPU_VRAM_BYTES=()
    GPU_VRAM_GB=()
    while IFS= read -r line; do
        [[ -n "$line" ]] || continue
        addr="${line%% *}"
        GPUS+=("$(echo "${line#*: }" | xargs)")
        bytes=$(gpu_vram_bytes "$addr")
        GPU_VRAM_BYTES+=("$bytes")
        if [[ -n "$bytes" ]]; then GPU_VRAM_GB+=("$(size_gb "$bytes")")
        else GPU_VRAM_GB+=(""); fi
    done < <(lspci -D 2>/dev/null | grep -E 'VGA|3D|Display' || true)
    if (( ${#GPUS[@]} )); then
        GPU_INFO=$(printf '%s\n' "${GPUS[@]}" | xargs)
    else
        GPU_INFO="None detected"
    fi
}

# get_info - collect some generall information
# Usage: get_info
# No arguments
get_info() {
    HOSTNAME=$(hostname)
    HOST_ADDR=$(hostname -I | awk '{print $1}')

    CPU_INFO=$(lscpu | grep 'Model name' | awk -F: '{print $2}' | xargs || true)    # some ARM lscpu have no 'Model name'
    detect_mainboard
    detect_ram
    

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

}

# status_line - a progress line that keeps its icon, or with heading=1 a fading section heading
# Usage: status_line "<line>" [heading: 0|1]
status_line() {
    if (( ${2:-0} )); then
        echo "$1..."    # echo turns a line ending in ... into a heading
        return
    fi
    printf '%s%s\n' "${GUM:+  }" "$1"
}

# info_line - one aligned "label  value" line: "<label padded to 15><value>", with gum the label muted.
# a line wider than the screen is wrapped at spaces, the continuation lines indented under the value, so the
# terminal (or the gum banner of the header, which wraps at its width) does not continue it at column 0
# Usage: info_line "<line>" | info_line <label> <value>
info_line() {
    local line="$1" indent label value cols width room pieces piece word sep out n i
    if (( $# == 2 )); then
        printf -v line '%-15s%s' "$1" "$2"
    elif (( $# > 2 )); then    # like echo: the arguments joined with spaces
        line="$*"
    fi
    indent="${line%%[! ]*}"
    if [[ "${line#"$indent"}" =~ ^([^[:space:]]+([[:space:]][^[:space:]]+)*)([[:space:]][[:space:]]+)(.*)$ ]]; then
        label="${BASH_REMATCH[1]}${BASH_REMATCH[3]}"
        value="${BASH_REMATCH[4]}"
    else
        label="" value="${line#"$indent"}"
    fi

    # the columns one line has: the terminal, with gum 2 less for its indent, and in the header (a $(...) of the
    # banner) 4 less again, since gum breaks an indented line from banner width - 4 on, at most 100 - 6
    cols=$(tput cols 2>/dev/null) || cols="${COLUMNS:-80}"
    [[ "$cols" =~ ^[0-9]+$ ]] || cols=80
    width=$cols
    if [[ -n "${GUM:-}" ]]; then
        width=$(( cols - 2 ))
        if [[ ! /dev/fd/1 -ef /dev/fd/${UI_STDOUT:-1} ]]; then
            width=$(ui_width)
            (( width > 100 )) && width=100
            width=$(( width - 4 ))
        fi
    fi

    # pieces: the value broken at spaces into parts that fit next to the label (a word longer than that broken hard)
    pieces=()
    room=$(( width - ${#indent} - ${#label} ))
    if [[ -z "$label" ]] || (( room < 10 )) || (( ${#line} <= width )); then
        pieces=("$value")
    else
        piece=""
        for word in $value; do
            while (( ${#word} > room )); do
                [[ -z "$piece" ]] || pieces+=("$piece")
                piece=""
                pieces+=("${word:0:room}")
                word="${word:room}"
            done
            if [[ -z "$piece" ]]; then piece="$word"
            elif (( ${#piece} + 1 + ${#word} <= room )); then piece+=" $word"
            else pieces+=("$piece"); piece="$word"
            fi
        done
        pieces+=("$piece")
    fi

    n=${#pieces[@]}
    for (( i = 0; i < n; i++ )); do
        if (( i == 0 )); then
            out="$indent$label${pieces[0]}"
            if [[ -n "${GUM:-}" && -z "$indent" && "${#line}" -ge 15 ]]; then
                out="$("$GUM" style --foreground "$UI_MUTED" "${line:0:15}")${pieces[0]}"
            fi
        else
            # on the installer's own stdout a line starting with spaces gets the step indent: start it with a colour instead
            sep=""
            [[ -z "${GUM:-}" || ! /dev/fd/1 -ef /dev/fd/${UI_STDOUT:-1} ]] || sep=$'\e[0m'
            out="$sep$indent$(printf '%*s' "${#label}" '')${pieces[i]}"
        fi
        echo "$out"
    done
}

# print_info_block - printing info block
# Usage: print_info_block
# No arguments
print_info_block() {
    # remote runs (--local-config) have no git checkout, so no version to show
    if [[ -z "${LOCAL_CONFIG:-}" ]]; then
        info_line "Rückgrat ver   ${RUECKGRAT_VERSION:----}"
        echo ""
    fi
    info_line "Host           $HOSTNAME"
    info_line "IP             $HOST_ADDR"
    info_line "OS             $PRETTY_NAME"
    info_line "Mainboard      ${MAINBOARD_INFO:---}"
    info_line "CPU            $CPU_INFO"
    info_line "RAM            ${RAM_INFO:---}"
    local i
    for (( i = 0; i < ${#GPUS[@]}; i++ )); do
        if [[ -n "${GPU_VRAM_GB[i]:-}" ]]; then
            info_line "GPU            ${GPUS[i]} (${GPU_VRAM_GB[i]} GB VRAM)"
        else
            info_line "GPU            ${GPUS[i]}"
        fi
    done
    if (( i == 0 )); then
        info_line "GPU            ${GPU_INFO:-None detected}"
    fi
    info_line "GPU Vendor     $GPU_VENDOR"
    info_line "Torch Backend  $TORCH_BACKEND"
    if [ "${GPU_VENDOR:-}" = "nvidia" ]; then
        info_line "NVIDIA driver  ${NVIDIA_DRIVER:----}"
        info_line "CUDA (driver)  ${NVIDIA_CUDA:----}"
        info_line "Torch CUDA     ${TORCH_CUDA_INDEX:----}"
    fi

    if [ "${GPU_VENDOR:-}" = "amd" ]; then
        info_line "Torch ROCM     ${TORCH_ROCM_INDEX:----}"
    fi

    echo ""
    info_line "Current dir    $(pwd)"
    info_line "Launched with  \"$(echo "$PARAMETERS" | sed -E 's/-p [^ ]+/-p ******/g')\""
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

# venv_works - true if python3 can create a venv with pip (needs the python3-venv package, "python3 -m venv --help" works without it)
venv_works() {
    local dir ok=0
    dir=$(mktemp -d)
    python3 -m venv "$dir/venv" &> /dev/null || ok=1
    rm -rf "$dir"
    return $ok
}

# Lookup table: package -> test command
declare -A pkg_check=(
    ["python3-venv"]="venv_works"
    ["pciutils"]="command -v lspci &> /dev/null"
    ["gnupg"]="command -v gpg &> /dev/null"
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
        status_line "✅ Using existing repo on branch '$(git branch --show-current)'."
        git pull &> /dev/null || true
    elif [[ -d "Rueckgrat-install" ]]; then
        cd Rueckgrat-install
        status_line "✅ Using existing repo on branch '$(git branch --show-current)'."
        git pull &> /dev/null || true
    else
        status_line "📥 Cloning fresh copy" 1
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
    if [[ ! $ip =~ $IP_PATTERN ]]; then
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
#   running (rueckgrat containers running),
#   listen (the listening TCP ports with what holds them, port:holder,...; holder: the container publishing the port,
#   else its process if ss shows it without a sudo password, else smbd for 445 while smbd runs, else empty)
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
# </dev/null: docker must not read the rest of this script from stdin
ss_out=$(ss -H -ltnp 2>/dev/null </dev/null || true)
docker_out=""
command -v docker >/dev/null 2>&1 && docker_out=$($d ps --format '{{.Names}} {{.Ports}}' 2>/dev/null </dev/null || true)
smbd=$(systemctl is-active smbd 2>/dev/null </dev/null || true)
printf '%s\n' "$ss_out" | awk -v docker_out="$docker_out" -v smbd="$smbd" '
BEGIN {
    n = split(docker_out, lines, "\n")
    for (i = 1; i <= n; i++) {
        split(lines[i], f, " ")
        m = split(substr(lines[i], length(f[1]) + 1), g, /, */)
        for (j = 1; j <= m; j++) {
            if (g[j] ~ /->/ && g[j] ~ /tcp/) {
                split(g[j], a, "->"); sub(/.*:/, "", a[1]); published[a[1]] = f[1]
            }
        }
    }
}
{
    port = $4; sub(/.*:/, "", port)
    if (port !~ /^[0-9]+$/) next
    listen[port] = 1
    if (match($0, /users:\(\("[^"]+"/)) {
        h = substr($0, RSTART + 9, RLENGTH - 10)
        if (!(port in holder) || holder[port] == "") holder[port] = h
    }
}
END {
    out = ""
    for (port in listen) {
        if (port in published) h = published[port]
        else if (port in holder && holder[port] != "") h = holder[port]
        else if (port == 445 && smbd == "active") h = "smbd"
        else h = ""
        out = out (out == "" ? "" : ",") port ":" h
    }
    print "listen=" out
}'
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
# uninstall. fills LAN_ADDRS, LAN_NAMES, LAN_SUDO, LAN_INSTALLED, LAN_CONTAINERS_RUNNING, LAN_LISTEN (same index). quick and quiet: no prompts,
# hosts without a key login are left out, the others that can't be used are listed with the reason.
# this machine: install --in-place and uninstall need no ssh to it, so it is checked directly
# Usage: lan_discover install|uninstall
lan_discover() {
    local mode="$1" direct=false subnets=() addrs=() addr tmp i=0 k v reason pids=()
    local -A info
    LAN_ADDRS=() LAN_NAMES=() LAN_SUDO=() LAN_INSTALLED=() LAN_CONTAINERS_RUNNING=() LAN_LISTEN=()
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
        pids+=($!)
        (( ++i % LAN_SCAN_JOBS == 0 )) && { wait "${pids[@]}"; pids=(); }
    done
    # only the probes: a bare wait would also wait for the gum spinner running in the background
    (( ${#pids[@]} )) && wait "${pids[@]}"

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
        LAN_LISTEN+=("${info[listen]:-}")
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
    holder=$(smb_listen_holder "${LAN_LISTEN[i]:-}" "$HUB_SMB_PORT_DEFAULT") && [[ "$holder" != rueckgrat_smb ]] &&
        label+="  ⚠️ port $HUB_SMB_PORT_DEFAULT in use by $([[ "$holder" == "?" ]] && echo "another program" || echo "$holder")"
    echo "$label"
}

# smb_listen_holder - what holds a TCP port in a listen list of the LAN scan (LAN_LISTEN), ? if it holds it but is
# unknown. Returns: 1 = the port is free
# Usage: smb_listen_holder <listen list> <port>
smb_listen_holder() {
    local list=",$1," entry
    [[ "$list" == *",$2:"* ]] || return 1
    entry="${list#*,$2:}"
    entry="${entry%%,*}"
    echo "${entry:-?}"
}

# smb_conflict - what holds the SMB port on the hub's host, if something other than Rückgrat's own rueckgrat_smb does
# (a reinstall over a running Rückgrat is fine). From the LAN scan, or probed now like the scan does for a host the
# scan did not see (-c, --no-scan, a typed address). Returns: 1 = free, or the host can't be probed
# Usage: smb_conflict <addr> <port>
smb_conflict() {
    local addr="$1" port="$2" i listen="" tmp holder found=false
    for i in "${!LAN_ADDRS[@]}"; do
        if [[ "${LAN_ADDRS[i]}" == "$addr" ]] || { is_local_host "$addr" && is_local_host "${LAN_ADDRS[i]}"; }; then
            listen="${LAN_LISTEN[i]:-}"
            found=true
            break
        fi
    done
    if ! $found; then
        tmp=$(mktemp -d)
        listen=$(lan_probe_host "$addr" "$tmp/known_hosts" true | sed -n 's/^listen=//p')
        rm -rf "$tmp"
    fi
    holder=$(smb_listen_holder "$listen" "$port") || return 1
    [[ "$holder" != rueckgrat_smb ]] || return 1
    [[ "$holder" != "?" ]] || holder=""
    echo "${holder:-another program}"
}

# smb_conflict_message - the warning and the fix for an SMB port held by something else
# Usage: smb_conflict_message <addr> <port> <holder>
smb_conflict_message() {
    echo "     ⚠️ Warning: SMB port $2 on $1 is already used by $3, the smb service can't start there"
    echo "        stop it there (e.g. sudo systemctl disable --now smbd nmbd), or use another share or SMB port"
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
            status_line "✅ Setup configuration"
            echo ""

            if [[ -n "$GUM" ]]; then
                "$GUM" style --padding "0 2" "$(info_line config "$CONFIG_FILE")"
            else
                echo "📂 found valid config at $CONFIG_FILE"
            fi

            mkdir -p "$WORKING_DIR/rueckgrat/config"
            cp -f "$CONFIG_FILE" "$WORKING_DIR/rueckgrat/config/infrastructure.json"
            CONFIG_FILE="$WORKING_DIR/rueckgrat/config/infrastructure.json"

            print_config_file_hint
            return
        else
            echo "❌ Error: Failed to load config from $CONFIG_FILE"
            exit 1
        fi
    fi

    REGISTRY_JSON="${REGISTRY_JSON:-$WORKING_DIR/rueckgrat/node/data/registry.json}"
    $GUM_UI || echo "Select hosts and their configuration"

    LAN_ADDRS=()
    $NO_SCAN || ui_spin "Looking for machines on the LAN" lan_discover install

    if $GUM_UI; then
        ui_setup
    else
        select_plan
    fi
    write_plan_config
}

# select_plan - the plain prompts: the target hosts one after another with their components, then the
# optional Hugging Face token, Cloudflare node, default users and the Android APK (asked once, after all hosts)
# Sets: HOSTS_JSON, CLOUDFLARE_JSON, USERS_JSON, CHAT_APK
select_plan() {
    local host_addr chosen=()
    HOSTS_JSON='[]'

    while true; do
        echo ""
        mapfile -t chosen < <(jq -r '.[].addr' <<< "$HOSTS_JSON")
        select_target_host "${chosen[@]}"
        host_addr=$REPLY
        [[ -z "$host_addr" ]] && break

        validate_ip "$host_addr"
        SETUP_HOST="$host_addr"   # the host select_file_share checks the SMB port of

        select_components

        HOSTS_JSON=$(jq --argjson host "$(host_json_from_selection "$host_addr")" '. + [$host]' <<< "$HOSTS_JSON")
    done

    if [[ -n "$(llm_warning "$HOSTS_JSON")" ]]; then
        echo ""
        llm_warning "$HOSTS_JSON"
    fi

    select_hf_token
    select_cloudflare "$HOSTS_JSON"
    select_default_users
    select_chat_apk
}

# llm_warning - the warning when no host of the plan runs llama-server, nothing otherwise
# Usage: llm_warning '<hosts json>'
llm_warning() {
    jq -e 'any(.[]; any(.node.services[]?; .type == "text_to_text"))' <<< "$1" >/dev/null ||
        echo "⚠️ Warning: no host runs llama-server, Rückgrat needs an LLM to answer"
}

# host_json_from_selection - one host of the config file from the INSTALL_* flags and settings that
# select_components (plain prompts) or the gum screens set
# Usage: host_json_from_selection <addr>   (prints the host json)
host_json_from_selection() {
    local host_addr="$1" host_json services_json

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
            services_json=$(jq '. + [{type: "text_to_image"}]' <<< "$services_json")
        fi

        if $INSTALL_TTS; then
            services_json=$(jq --arg model "$TTS_MODEL" \
                '. + [{type: "text_to_speech", model: $model}]' <<< "$services_json")
        fi

        if $INSTALL_STT; then
            services_json=$(jq --arg workers "$STT_WORKERS" \
                '. + [{type: "speech_to_text", workers: ($workers | tonumber)}]' <<< "$services_json")
        fi

        if $INSTALL_EMBEDDING; then
            services_json=$(jq '. + [{type: "text_to_embedding"}]' <<< "$services_json")
        fi

        if $INSTALL_DECISION; then
            services_json=$(jq '. + [{type: "text_to_decision"}]' <<< "$services_json")
        fi

        if $INSTALL_CAMERAS; then
            services_json=$(jq '. + [{type: "camera_relay"}]' <<< "$services_json")
        fi

        host_json=$(jq --arg port "$NODE_PORT" --argjson services "$services_json" \
            '. + {node: {port: ($port | tonumber), services: $services}}' <<< "$host_json")
    fi

    if $INSTALL_HUB; then
        # hub.secret_key signs the hub's login tokens, saved here like cloudflare.token (empty = not saved)
        host_json=$(jq --arg port "$HUB_PORT" --arg signup_mode "$SIGNUP_MODE" --arg secret_key "$HUB_SECRET_KEY" \
            --arg fetch_allow "${HUB_FETCH_ALLOW:-}" --arg nomad_url "${HUB_NOMAD_URL:-}" \
            --arg meilisearch_port "${HUB_MEILISEARCH_PORT:-}" --arg meili_default "$HUB_MEILISEARCH_PORT_DEFAULT" \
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
                        + (if $nomad_url == "" then {} else {nomad_url: $nomad_url} end)
                        + (if $nomad_url == "" or $meilisearch_port == "" or $meilisearch_port == $meili_default then {}
                           else {meilisearch_port: ($meilisearch_port | tonumber)} end))}' <<< "$host_json")
    fi

    if $INSTALL_CHAT; then
        host_json=$(jq '. + {chat: {}}' <<< "$host_json")
    fi

    if $INSTALL_SURVEILLANCE; then
        host_json=$(jq --arg host "$SURVEILLANCE_HUB_HOST" --arg port "$SURVEILLANCE_HUB_PORT" \
            '. + {surveillance: {hub_host: $host, hub_port: ($port | tonumber)}}' <<< "$host_json")
    fi

    echo "$host_json"
}

# write_plan_config - write HOSTS_JSON, CLOUDFLARE_JSON, USERS_JSON, HF_TOKEN and CHAT_APK to the config file.
# The Hugging Face token is one for all nodes, saved top-level as "hf_token" (like cloudflare.token, empty = not saved)
write_plan_config() {
    CONFIG_FILE="$WORKING_DIR/rueckgrat/config/infrastructure.json"
    jq --argjson cloudflare "$CLOUDFLARE_JSON" --argjson users "$USERS_JSON" --arg hf_token "${HF_TOKEN:-}" \
        --argjson chat_apk "$CHAT_APK" \
        '{hosts: ., cloudflare: $cloudflare, users: $users}
         + (if $hf_token == "" then {} else {hf_token: $hf_token} end) + {chat_apk: $chat_apk}' <<< "$HOSTS_JSON" > "$CONFIG_FILE"
    [[ -n "${GUM:-}" ]] || print_config_file_hint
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
        USERS_JSON=$(users_add "$USERS_JSON" "$name" "$email")
    done
}

# users_add - the "users" list with one more user, an empty email is null
# Usage: users_add '<users json>' <name> [email]
users_add() {
    jq -c --arg name "$2" --arg email "${3:-}" \
        '. + [{name: $name, email: (if $email == "" then null else $email end)}]' <<< "$1"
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
    local cf_addr token
    CLOUDFLARE_JSON='{"enabled": false}'

    echo ""
    service_hint " " cloudflare
    read_tty "Would you also like a Cloudflare node (tunnel to the hub)? (y/N): " "n"
    if ! [[ "$REPLY" =~ ^[Yy]$ ]]; then
        echo -e "\e[1A\e[K [⚫] Cloudflare"
        return
    fi
    if ! jq -e 'any(.[]; .hub)' <<< "$hosts_json" >/dev/null; then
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

    CLOUDFLARE_JSON=$(cloudflare_json "$hosts_json" "$cf_addr" "$token")
}

# cloudflare_json - the "cloudflare" block of the config: cloudflared on <addr>, tunnel to the first hub of the hosts.
# off without a hub, an address or a token
# Usage: cloudflare_json '<hosts json>' <addr> <token>
cloudflare_json() {
    jq -c --arg addr "$2" --arg token "$3" --arg default_port "$HUB_PORT_DEFAULT" '
        [.[] | select(.hub)][0] as $hub
        | if $hub == null or $addr == "" or $token == "" then {enabled: false}
          else {enabled: true, addr: $addr, hub_addr: $hub.addr, hub_port: ($hub.hub.port // ($default_port | tonumber)),
                token: $token} end' <<< "$1"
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
            [[ "$REPLY" =~ $SECRET_KEY_PATTERN ]] && break
            echo -e "\e[1A\e[K     ⚠️ at least 32 characters of A-Z a-z 0-9 . _ ~ + / = -"
        done
        if [[ "$REPLY" == "none" ]]; then
            echo -e "\e[1A\e[K     Secret key: none (hub uses its public default key)"
            return
        fi
        HUB_SECRET_KEY="$REPLY"
    fi
    if [[ -z "$HUB_SECRET_KEY" ]]; then
        HUB_SECRET_KEY=$(new_secret_key)
        echo -e "\e[1A\e[K     Secret key: generated (${#HUB_SECRET_KEY} characters)"
    else
        # the input is hidden, so confirm that something arrived without showing it
        echo -e "\e[1A\e[K     Secret key: ******** (${#HUB_SECRET_KEY} characters)"
    fi
}

# new_secret_key - a random key for the hub's login tokens (HUB_SECRET_KEY)
new_secret_key() {
    openssl rand -hex 32 2>/dev/null || od -An -tx1 -N32 /dev/urandom | tr -d ' \n'
}

# select_nomad - Ask where Project NOMAD runs in the network (optional): its offline library and map are the
# hub's fallbacks without internet. Saved in the hub host's config as "hub.nomad_url" -> NOMAD_URL in .env.
# Changeable later without a reinstall on the hub's Cluster page (Cluster Setup, NOMAD)
# Usage: select_nomad
# Sets: HUB_NOMAD_URL ("" = none), HUB_MEILISEARCH_PORT (the Meilisearch port on the NOMAD host, 8600 unless changed)
select_nomad() {
    HUB_NOMAD_URL=""
    HUB_MEILISEARCH_PORT=""
    [[ "${YES:-false}" == true ]] && return 0
    service_hint "     " nomad
    read_tty "NOMAD url (e.g. http://[IP]:8080, empty=none): " ""
    local url
    url=$(nomad_base_url "$REPLY")
    if [[ -z "$url" ]]; then
        echo -e "\e[1A\e[K     NOMAD: none"
        return 0
    fi
    HUB_NOMAD_URL="$url"
    if curl -fsS -m 5 "$url/api/health" >/dev/null 2>&1; then
        echo -e "\e[1A\e[K     NOMAD: $url ✅"
    else
        echo -e "\e[1A\e[K     NOMAD: $url (⚠️ not reachable right now, kept anyway)"
    fi
    # optional: Meilisearch next to NOMAD, which the hub's offline search finds on this port of the NOMAD host
    read_setting "     Meilisearch port on the NOMAD host (optional, used when Meilisearch runs there)" \
        "$HUB_MEILISEARCH_PORT_DEFAULT" "$PORT_PATTERN"
    HUB_MEILISEARCH_PORT=$REPLY
    echo -e "\e[1A\e[K     Meilisearch port: $HUB_MEILISEARCH_PORT"
}

# nomad_base_url - NOMAD's address as http(s)://host[:port], without a path ("" stays "")
# Usage: nomad_base_url <url as typed>
nomad_base_url() {
    local url="${1// /}"
    [[ -n "$url" ]] || return 0
    [[ "$url" =~ ^https?:// ]] || url="http://$url"
    sed -E 's#^(https?://[^/]+).*#\1#' <<< "$url"
}

# select_file_share - Ask whether and how the hub shares the AI's files as a network drive: none (the default), webdav
# (served by the hub) or smb (the smb service next to it) and, if shared, which file and folder names it leaves out
# (HUB_FILE_SHARE_EXCLUDE_DEFAULT offered). Saved in the hub host's config as "hub.file_share" -> HUB_FILE_SHARE and
# HUB_FILE_SHARE_EXCLUDE in .env. smb: also its port on this machine (HUB_SMB_PORT_DEFAULT offered) -> HUB_SMB_PORT
# Usage: select_file_share
# Sets: HUB_FILE_SHARE (none, webdav or smb), HUB_FILE_SHARE_EXCLUDE (comma separated, "" when none),
#       HUB_SMB_PORT ("" unless smb)
select_file_share() {
    local holder
    HUB_FILE_SHARE_EXCLUDE=""
    HUB_SMB_PORT=""
    service_hint "     " file_share
    while true; do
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
        read_setting "Names not shared (comma separated)?" "$HUB_FILE_SHARE_EXCLUDE_DEFAULT" "$NAMES_PATTERN"
        HUB_FILE_SHARE_EXCLUDE=$(names_list "$REPLY")
        echo -e "\e[1A\e[K     Not shared: $HUB_FILE_SHARE_EXCLUDE"
        [[ "$HUB_FILE_SHARE" == smb ]] || return 0
        read_setting "SMB port?" "$HUB_SMB_PORT_DEFAULT" "$PORT_PATTERN"
        HUB_SMB_PORT=$REPLY
        echo -e "\e[1A\e[K     SMB port: $HUB_SMB_PORT"
        # the LAN scan's result for this host: another share or port, continue anyway, or stop
        if [[ -n "${SETUP_HOST:-}" ]] && holder=$(smb_conflict "$SETUP_HOST" "$HUB_SMB_PORT"); then
            smb_conflict_message "$SETUP_HOST" "$HUB_SMB_PORT" "$holder"
            if [[ "$YES" == true ]]; then
                echo "     ❌ Error: stopping, -y does not continue with an SMB port that is in use"
                exit 1
            fi
            while true; do
                read_tty "     Choose another share or SMB port (c), continue anyway (y), or stop? [stop]: " "stop"
                case "$REPLY" in
                    [Cc]*) continue 2 ;;
                    [Yy]*) SMB_CONFLICT_OK["$SETUP_HOST:$HUB_SMB_PORT"]=1; return 0 ;;
                    [Ss]*|"") echo "     ❌ Error: installation stopped, free SMB port $HUB_SMB_PORT on $SETUP_HOST and start again"; exit 0 ;;
                    *) echo "     ⚠️ please answer c, y or stop" ;;
                esac
            done
        fi
        return 0
    done
}

# names_list - comma separated names without the spaces around them
names_list() {
    sed -E 's/ *, */,/g; s/^ +//; s/[ ,]+$//' <<< "$1"
}

# select_maintenance - the hub's maintenance (conversation summaries): a nightly window with a big batch,
# and small batches during the day. times are each user's local time
# Sets: HUB_MAINTENANCE_START, HUB_MAINTENANCE_END, HUB_MAINTENANCE_BATCH, HUB_MAINTENANCE_INTERVAL, HUB_MAINTENANCE_SMALL_BATCH
select_maintenance() {
    local hhmm="$HHMM_PATTERN" number="$NUMBER_PATTERN"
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
    local number="$NUMBER_PATTERN" positive="$POSITIVE_PATTERN"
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
    local indent="$1" key="$2" line lead="💡"
    [[ "$SERVICE_HINTS_SHOWN" == *" $key "* ]] && return 0
    SERVICE_HINTS_SHOWN+="$key "
    while IFS= read -r line; do
        echo "${indent}${lead} $line"
        lead="  "     # a second line goes under the first one's text
    done < <(service_hint_text "$key")
}

# service_hint_text - what a component brings and what is missing without it, one or two lines
# Usage: service_hint_text <key>   (see service_hint, also apk and users)
service_hint_text() {
    local lines=()
    case "$1" in
        chat)       lines=("The Rückgrat chat app. Chat, voice and the transcribe app. An Android build is offered at the end of the install as well.") ;;
        hub)        lines=("This is the server the apps log in to. Exactly one is required.") ;;
        node)       lines=("Runs the AI services. One or more machines can be nodes.") ;;
        llm)        lines=("The LLM writes every reply, plans background jobs and calls the tools. At least one is required") ;;
        instruct)   lines=("A small, fast instruct LLM that improves tool detection next to Laya.") ;;
        hf_token)   lines=("Some models on Hugging Face (gated ones) can only be downloaded with your access token") ;;
        image)      lines=("Image tools (pictures on request, contact photos) and contact profile pictures.") ;;
        tts)        lines=("Replies read aloud, text into audio files.") ;;
        stt)        lines=("Speak into the chat with the mic, record in the transcribe app") ;;
        embedding)  lines=("This is the long-term memory of your contacts.") ;;
        cameras)    lines=("Finds the IP cameras (ONVIF, mDNS, RTSP) in this machine's network and relays their live streams (go2rtc) through the hub to the surveillance app.") ;;
        surveillance) lines=("A desktop app to watch your camera feeds live and look back through their timelines.") ;;
        decision)   lines=("Tool detection using Laya. Laya is less resource hungry but also less accurate.") ;;
        cloudflare) lines=("Reach the hub from outside your network through a Cloudflare tunnel, requires no open ports.") ;;
        file_share) lines=("Mount your contacts files (one folder per contact) as a network drive on your computers, log in with your hub user.") ;;
        nomad)      lines=("Use project NOMAD as your offline internet. Rückgrat will use it just like the internet but offline" ) ;;
        apk)        lines=("The chat app for Android phones, built on this machine at the end of the install.") ;;
        users)      lines=("Create some default users right with the installation.") ;;
        *)          return 0 ;;
    esac
    printf '%s\n' "${lines[@]}"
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

# config_hf_token - the Hugging Face token of a config: its top-level "hf_token", else the first node's (configs before #278)
# Usage: config_hf_token <config json>
config_hf_token() {
    jq -r '.hf_token // first(.hosts[]?.node.hf_token // empty) // .node.hf_token // empty' <<< "$1"
}

# select_hf_token - Ask for a Hugging Face access token (optional), for the gated models the node downloads. The input is
# hidden and never printed. Asked once, after all hosts, when a node downloads an LLM. Saved top-level in the config as
# "hf_token" -> HF_TOKEN in the .env of every node. Empty: not saved, a token already in .env stays
# Usage: select_hf_token
# Sets: HF_TOKEN ("" = none)
select_hf_token() {
    HF_TOKEN=""
    jq -e 'any(.[].node.services[]?; .type == "text_to_text" or .type == "text_to_instruct")' <<< "$HOSTS_JSON" >/dev/null \
        || return 0
    [[ "${YES:-false}" == true ]] && return 0
    echo ""
    service_hint "     " hf_token
    while true; do
        read_tty_s "     Hugging Face token (empty = none, a saved one stays): "
        [[ -z "$REPLY" || "$REPLY" =~ $HF_TOKEN_PATTERN ]] && break     # .env and sed safe characters only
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
    HUB_MEILISEARCH_PORT=""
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
        read_setting "     Hub host name (or IP address, then $SURVEILLANCE_HUB_HOST_DEFAULT is added to /etc/hosts)" "$SURVEILLANCE_HUB_HOST_DEFAULT" "$HOST_NAME_PATTERN"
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
            mapfile -t models < <(llm_models)
            DEFAULT_IDX=0
            for i in "${!models[@]}"; do
                if [[ "${models[i]}" == "$LLAMA_SERVER_MODEL_DEFAULT" ]]; then DEFAULT_IDX=$((i+1)); break; fi
            done
            for i in "${!models[@]}"; do
                if [ "$i" -eq "$((DEFAULT_IDX - 1))" ]; then echo "         $((i+1))) ⭐ ${models[i]}"; else echo "         $((i+1))) ${models[i]}"; fi
            done
            read_tty "         📋 Select model by index [$DEFAULT_IDX]: " "$DEFAULT_IDX"
            idx=$REPLY
            INSTALL_LLAMA_MODEL="${models[idx-1]}"
            llama_server_defaults "$INSTALL_LLAMA_MODEL"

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
            read_setting "STT workers (parallel transcriptions)?" "$STT_WORKERS_DEFAULT" "$POSITIVE_PATTERN"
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
            mapfile -t models < <(llm_models)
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
    fi

    read_tty "Models folder? [$HOST_MODELS_DIR_DEFAULT]: " "$HOST_MODELS_DIR_DEFAULT" $YES
    HOST_MODELS_DIR="$REPLY"
    echo -e "\e[1A\e[K     Models: $HOST_MODELS_DIR"
}

# llm_models - the LLMs of the model registry, one per line
llm_models() {
    jq -r 'to_entries[] | select(.value.type == "llm") | .key' "$REGISTRY_JSON"
}

# llama_server_defaults - the llama-server settings of an LLM: its registry "llama" block, else the defaults
# Usage: llama_server_defaults <model>
# Sets: LLAMA_SERVER_MAX_CONTEXT, LLAMA_SERVER_GPU_LAYERS, LLAMA_SERVER_FLASH_ATTN, LLAMA_SERVER_TEMP,
#       LLAMA_SERVER_N_PARALLEL, LLAMA_SERVER_EXTRA_ARGS
llama_server_defaults() {
    eval "$(jq -r --arg k "$1" --arg np "$LLAMA_SERVER_N_PARALLEL_DEFAULT" --arg mc "$LLAMA_SERVER_MAX_CONTEXT_DEFAULT" --arg gl "$LLAMA_SERVER_GPU_LAYERS_DEFAULT" --arg fa "$LLAMA_SERVER_FLASH_ATTN_DEFAULT" --arg tp "$LLAMA_SERVER_TEMP_DEFAULT" '
    .[$k].llama // {} | [
        "LLAMA_SERVER_MAX_CONTEXT=\(.max_context // $mc | @sh)",
        "LLAMA_SERVER_GPU_LAYERS=\(.gpu_layers // $gl | @sh)",
        "LLAMA_SERVER_FLASH_ATTN=\(.flash_attn // $fa | @sh)",
        "LLAMA_SERVER_TEMP=\(.temp // $tp | @sh)",
        "LLAMA_SERVER_N_PARALLEL=\(.n_parallel // $np | @sh)",
        "LLAMA_SERVER_EXTRA_ARGS=\(.extra_args // "" | @sh)"
    ] | join("\n")
    ' "$REGISTRY_JSON")"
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
  "  "+($h.node.services[]? | "    [✅] \(.type)" + (if .type == "text_to_speech" then " (\(.model // "chatterbox"))" else "" end) + (if .workers then " (\(.workers) workers)" else "" end) + (if .type == "camera_relay" then " (host network)" else "" end))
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
    if $GUM_UI; then
        ui_confirm
        return
    fi
    if [[ -n "${GUM:-}" ]]; then
        # the gum summary, without its question with -y
        LAN_ADDRS=() LAN_NAMES=()
        ui_summary
    else
        print_section
        echo "Installation plan:"

        format_hosts
        echo ""
        format_extras

        echo ""
    fi
    [[ -n "${GUM:-}" && "$YES" == true ]] && return 0
    read_tty "Execute this plan? (Y/n): " "Y" $YES
    if ! [[ $REPLY =~ ^[Yy]$ ]]; then
        echo "⚠️ Warning: Aborted by user"
        exit 0
    fi
}

# format_extras - the Cloudflare node and the Android APK of the plan, one line each
format_extras() {
    jq -r 'if .cloudflare.enabled == true
           then "Cloudflare: [✅] cloudflared on \(.cloudflare.addr) -> hub \(.cloudflare.hub_addr):\(.cloudflare.hub_port)"
           else "Cloudflare: [⚫]" end' "$CONFIG_FILE"
    # configs from before this option have no "chat_apk" key -> false
    jq -r 'if (.chat_apk // false) == true
           then "Android APK: [✅] chat client, built on this machine"
           else "Android APK: [⚫]" end' "$CONFIG_FILE"
}

# ===============================================
# Terminal UI - the interactive setup as a tree of gum screens (github.com/charmbracelet/gum):
#   hosts › features of each host › a settings form per feature › extras › summary
# every screen shows where you are in its title bar, esc goes one screen back. gum is downloaded on the first
# run (pinned, sha256 checked like nfpm) to ~/.cache/rueckgrat. -c, -y, --plain, no terminal or no gum (offline):
# the plain prompts above. both set the same variables and write the config with host_json_from_selection
# ===============================================

readonly GUM_VERSION="2.0.2"
readonly GUM_SHA256_X86_64="d842e06d93dbed90af48cb8dd10698db6f22e331fc40346bb37bbc753109edc2"
readonly GUM_SHA256_ARM64="8ebf8b54ec1e8c81f2bb58b59ff9b70998186a4d11375f0cf357b80e0ccfa1d5"

readonly UI_ACCENT=45      # cyan, like the plain section lines
readonly UI_OK=114         # green
readonly UI_MUTED=245      # grey
readonly UI_WARN=214       # orange

# the services of a node: flag|label|service_hint key
readonly UI_NODE_SERVICES=(
    "INSTALL_LLAMA|LLM (llama-server)|llm"
    "INSTALL_IMAGE_GEN|Image generation|image"
    "INSTALL_TTS|Text to speech (Chatterbox)|tts"
    "INSTALL_STT|Speech to text (faster-whisper)|stt"
    "INSTALL_EMBEDDING|Text embeddings (memory)|embedding"
    "INSTALL_DECISION|Decisions (Laya)|decision"
    "INSTALL_INSTRUCT|Instruct LLM|instruct"
    "INSTALL_CAMERAS|Camera relay|cameras"
)

# gum_asset - the gum release file for a cpu and its sha256
# Usage: gum_asset [cpu]   (default: uname -m)   -> "<file> <sha256>"
# Returns: 1 for a cpu without a gum release here
gum_asset() {
    case "${1:-$(uname -m)}" in
        x86_64|amd64) echo "gum_${GUM_VERSION}_Linux_x86_64.tar.gz $GUM_SHA256_X86_64" ;;
        aarch64|arm64) echo "gum_${GUM_VERSION}_Linux_arm64.tar.gz $GUM_SHA256_ARM64" ;;
        *) return 1 ;;
    esac
}

# gum_fetch - the path of the pinned gum, downloaded once to ~/.cache/rueckgrat (fetch_verified checks the sha256)
# Returns: 1 without a gum for this cpu, or when the download failed (offline), nothing is left behind then
gum_fetch() {
    local spec asset sha dir
    spec=$(gum_asset) || return 1
    read -r asset sha <<< "$spec"
    dir="${XDG_CACHE_HOME:-$HOME/.cache}/rueckgrat/gum-$GUM_VERSION"
    if [[ ! -x "$dir/gum" ]]; then
        fetch_verified "https://github.com/charmbracelet/gum/releases/download/v$GUM_VERSION/$asset" "$sha" "$dir.tar.gz" >/dev/null || return 1
        mkdir -p "$dir"
        if ! tar -xzf "$dir.tar.gz" -C "$dir" --strip-components=1 "${asset%.tar.gz}/gum"; then
            rm -rf "$dir" "$dir.tar.gz"
            return 1
        fi
        rm -f "$dir.tar.gz"
    fi
    echo "$dir/gum"
}

# ui_init - gum for the style of all output, in every mode: fetched or from the cache, also with -y or no terminal.
# The gum screens and questions only on a terminal without -y (GUM_UI). --plain keeps the plain output
# Sets: GUM (the path of gum, "" = plain output), GUM_UI (true = the gum screens)
ui_init() {
    GUM=""
    GUM_UI=false
    [[ "$PLAIN" != true ]] || return 0
    if ! GUM=$(gum_fetch); then
        GUM=""
        [[ "$YES" == true || ! -t 1 ]] || echo "⚠️ Warning: could not get gum (offline?), using the plain questions"
        return 0
    fi
    export GUM_CHOOSE_CURSOR="› " GUM_CHOOSE_CURSOR_PREFIX="○ " GUM_CHOOSE_UNSELECTED_PREFIX="○ " GUM_CHOOSE_SELECTED_PREFIX="● "
    export GUM_CHOOSE_CURSOR_FOREGROUND=$UI_ACCENT GUM_CHOOSE_SELECTED_FOREGROUND=$UI_OK GUM_CHOOSE_HEADER_FOREGROUND=$UI_ACCENT
    export GUM_INPUT_PROMPT="› " GUM_INPUT_PROMPT_FOREGROUND=$UI_ACCENT GUM_INPUT_CURSOR_FOREGROUND=$UI_ACCENT GUM_INPUT_HEADER_FOREGROUND=$UI_ACCENT
    export GUM_SPIN_SPINNER_FOREGROUND=$UI_ACCENT
    # styled parts are made in $(...), not on the terminal: without this gum leaves out their colours
    export CLICOLOR_FORCE=1
    [[ "$YES" != true && -t 1 ]] || return 0
    { : </dev/tty; } 2>/dev/null || return 0
    GUM_UI=true
}

# ui_gum - gum on the terminal. Ctrl-C ends the installer like everywhere else (its INT trap), other exit codes
# are returned: 1 = esc
ui_gum() {
    local rc=0
    "$GUM" "$@" </dev/tty || rc=$?
    if (( rc == 130 )); then kill -INT $$; fi
    return $rc
}

# ui_width - the width of the screens: the terminal, at most 100
ui_width() {
    local cols
    cols=$(tput cols 2>/dev/null || echo 80)
    echo $(( cols > 102 ? 100 : cols - 2 ))
}

# ui_rule - a full width horizontal line in the accent colour, like print_section
# Usage: ui_rule
ui_rule() {
    "$GUM" style --foreground "$UI_ACCENT" "$(printf '─%.0s' $(seq "$(tput cols 2>/dev/null || echo 80)"))"
}

# ui_banner - lines between two horizontal lines, the first line bold (header and end of the install)
# Usage: ui_banner <title> [line]...
ui_banner() {
    local title="$1"
    shift
    ui_rule
    "$GUM" style --padding "0 2" --width "$(ui_width)" "$("$GUM" style --bold --foreground "$UI_ACCENT" "$title")" "$@"
}

# ui_screen - a fresh screen: the title bar with where you are, then hint lines
# Usage: ui_screen <where> [hint]...   (where: sections joined by " › ", shown capitalised with a cyan /)
ui_screen() {
    local where="" sep section rest="$1›"
    shift
    sep=$("$GUM" style --foreground "$UI_ACCENT" " / ")
    while [[ -n "$rest" ]]; do
        section="${rest%%›*}" rest="${rest#*›}"
        section="${section# }" section="${section% }"
        [[ "$section" == "host "* ]] || section="${section^}"
        where+="${where:+$sep}$("$GUM" style --bold "$section")"
    done
    [[ ! -t 1 ]] || printf '\033[H\033[2J'    # not when the output is piped
    ui_rule
    if [[ -t 1 ]]; then
        # a fresh screen gets the installer title, piped output keeps the header from the start
        "$GUM" style --padding "0 2" --width "$(ui_width)" \
            "$("$GUM" style --bold --foreground "$UI_ACCENT" "Rückgrat installer")$($GUM_UI && [[ -z "$CONFIG_ARG" ]] && "$GUM" style --foreground "$UI_MUTED" "                                 [esc] back")" \
            ""
    fi
    "$GUM" style --padding "0 2" --width "$(ui_width)" "$where"
    ui_rule
    if (( $# )); then
        "$GUM" style --foreground "$UI_MUTED" --padding "0 3" --width "$(ui_width)" "$@"
    fi
    echo ""
}

# ui_spin - run a command with a spinner, its output is kept in UI_SPIN_OUTPUT. without gum: the command as it is
# Usage: ui_spin <title> <command> [args]...
ui_spin() {
    local title="$1" out spinner rc=0
    shift
    UI_SPIN_OUTPUT=""
    if ! $GUM_UI; then
        "$@"
        return
    fi
    out=$(mktemp)
    "$GUM" spin --padding "0 2" --title "$title" -- sleep 86400 </dev/tty &
    spinner=$!
    "$@" > "$out" 2>&1 || rc=$?
    kill "$spinner" 2>/dev/null || true
    wait "$spinner" 2>/dev/null || true
    UI_SPIN_OUTPUT=$(<"$out")
    rm -f "$out"
    return $rc
}

# ui_hint - a label with what it brings (service_hint_text) in one paragraph, for the hints of a screen.
# nothing without a hint
# Usage: ui_hint <label> <hint key>
ui_hint() {
    local text
    text=$(service_hint_text "$2")
    [[ -n "$text" ]] || return 0
    # the text coloured itself: after the label's colour reset it would lose the hint colour until the line wraps
    echo "$("$GUM" style --foreground "$UI_ACCENT" "$1")  $("$GUM" style --foreground "$UI_MUTED" "${text//$'\n'/ }")"
}

# ui_host_title - an address with the machine's name if the LAN search found it
ui_host_title() {
    local addr="$1" i
    for i in "${!LAN_ADDRS[@]}"; do
        if [[ "${LAN_ADDRS[i]}" == "$addr" ]]; then
            echo "$addr (${LAN_NAMES[i]})"
            return
        fi
    done
    echo "$addr"
}

# ui_pick_flags - a multi-select of on/off settings, the ones that are on now are selected. hints: what each brings
# Usage: ui_pick_flags <where> "<flag variable>|<label>|<hint key>"...   Returns: 1 = back
ui_pick_flags() {
    local where="$1" spec var label key labels=() selected=() hints=() hint picked
    shift
    for spec in "$@"; do
        IFS='|' read -r var label key <<< "$spec"
        labels+=("$label")
        [[ "${!var}" == true ]] && selected+=("$label")
        hint=$(ui_hint "$label" "$key")
        [[ -z "$hint" ]] || hints+=("$hint")
    done
    ui_screen "$where" "${hints[@]}"
    picked=$(ui_gum choose --no-limit --header "" \
        --selected "$(IFS=,; echo "${selected[*]}")" "${labels[@]}") || return
    for spec in "$@"; do
        IFS='|' read -r var label key <<< "$spec"
        if grep -qxF "$label" <<< "$picked"; then printf -v "$var" true; else printf -v "$var" false; fi
    done
}

# ui_value - how a form shows a field's value, secrets only by their length
# Usage: ui_value <variable> <kind>
ui_value() {
    local value="${!1}"
    if [[ "$2" == secret || "$2" == key ]] && [[ -n "$value" && "$value" != none ]]; then
        echo "●●●●●●●● (${#value} characters)"
    else
        echo "${value:-none}"
    fi
}

# ui_form - a settings form: every field with its value, prefilled. the cursor starts on "continue", so enter keeps
# them all, a field opens its own question. the fields come from a function, so a field can depend on another's value
# field: "<variable>|<label>|<kind>|<pattern variable or the choices>|<hint key>|<what an answer looks like>"
# a choice field shows its choices next to the value, like [invite|open]
# "-|<title>" starts a section: a "── <title> ───" row, its fields one further in (gum can't skip rows: enter there does nothing)
#   kind: text, secret (hidden, "none" = none), key (a secret that can also be generated), choice, model (an LLM of the registry)
# Usage: ui_form <where> <fields function> [hint]...   Returns: 1 = back
ui_form() {
    local where="$1" fields_fn="$2" rows i pick var label kind arg options value section indent
    shift 2
    local fields=() sections=()
    while true; do
        mapfile -t fields < <("$fields_fn")
        rows=("✔ continue"$'\t'"0")
        section=""
        for i in "${!fields[@]}"; do
            IFS='|' read -r var label kind arg _ <<< "${fields[i]}"
            sections[i]="$section"
            if [[ "$var" == - ]]; then
                section="$label"
                rows+=("  $("$GUM" style --foreground "$UI_ACCENT" "──") $("$GUM" style --foreground 15 "$label") $(
                    "$GUM" style --foreground "$UI_ACCENT" "$(printf '─%.0s' $(seq $(( 60 - ${#label} ))))")"$'\t'"-")
                continue
            fi
            options=""
            [[ "$kind" != choice ]] || options="[${arg// /|}]"
            value=$(ui_value "$var" "$kind")
            # padded by characters, not bytes (●), and a tab between label and pick: the choices have a |
            # a section's fields one further in, the values stay in one column
            indent="${section:+ }"
            rows+=("$(printf '  %s%-*s %s%*s %s' "$indent" $(( 34 - ${#indent} )) "$label" "$value" $(( 26 - ${#value} )) "" "$options")"$'\t'"$(( i + 1 ))")
        done
        ui_screen "$where" "$@"
        pick=$(ui_gum choose --label-delimiter $'\t' --height 20 --header "enter changes a setting" "${rows[@]}") || return
        [[ "$pick" != - ]] || continue
        (( pick == 0 )) && return 0
        ui_edit "$where${sections[pick - 1]:+ › ${sections[pick - 1]}}" "${fields[pick - 1]}"
    done
}

# ui_edit - the question of one form field, asked until the answer fits. esc keeps the value
# Usage: ui_edit <where> <field>
ui_edit() {
    local where="$1" var label kind arg key rule value pick hints=()
    IFS='|' read -r var label kind arg key rule <<< "$2"
    where+=" › $label"
    if [[ "$kind" == key ]]; then
        ui_screen "$where"
        pick=$(ui_gum choose --header "$label" "✔ keep it" "↻ generate a new one" "✎ type one") || return 0
        case "$pick" in
            ↻*) printf -v "$var" '%s' "$(new_secret_key)" ;;
            ✎*) ui_edit "$1" "$var|$label|secret|$arg|$key|$rule" ;;
        esac
        return 0
    fi
    [[ -z "$key" ]] || hints+=("$(service_hint_text "$key")")
    case "$kind" in
        choice)
            ui_screen "$where" "${hints[@]}"
            # shellcheck disable=SC2086 # the choices are words
            value=$(ui_gum choose --header "$label" --selected "${!var}" $arg) || return 0
            ;;
        model)
            local models=()
            mapfile -t models < <(llm_models)
            ui_screen "$where" "${hints[@]}"
            value=$(ui_gum choose --height 15 --header "$label" --selected "${!var}" "${models[@]}") || return 0
            ;;
        *)
            while true; do
                ui_screen "$where" "${hints[@]}"
                if [[ "$kind" == secret ]]; then
                    value=$(ui_gum input --password --header "$label" --placeholder "empty keeps it, none = no $label") || return 0
                    [[ -n "$value" ]] || return 0
                    [[ "$value" == none ]] && break
                else
                    value=$(ui_gum input --header "$label" --value "${!var}" \
                        --placeholder "${rule:-type the ${label,,}}") || return 0
                fi
                [[ "$value" =~ ${!arg} ]] && break
                hints=("$("$GUM" style --foreground "$UI_WARN" "⚠️ ${rule:-please answer like ${!var:-the example}}")")
            done
            ;;
    esac
    printf -v "$var" '%s' "$value"
}

# ui_select_hosts - the first screen: the machines found on the LAN and the typed addresses, then ui_more_hosts
# Sets: UI_HOSTS (the selected addresses), UI_TYPED (the typed ones)   Returns: 1 = esc
ui_select_hosts() {
    local addrs labels selected picked i label intro=()
    intro=("Pick the machines to install Rückgrat on, then what each of them runs.")
    if grep -q '⏭️' <<< "${UI_SPIN_OUTPUT:-}"; then
        intro+=("" "Found but not usable:" "$(grep '⏭️' <<< "$UI_SPIN_OUTPUT")")
    fi
    while true; do
        addrs=("${LAN_ADDRS[@]}" "${UI_TYPED[@]}")
        if (( ${#addrs[@]} )); then
            labels=()
            selected=()
            for i in "${!addrs[@]}"; do
                if (( i < ${#LAN_ADDRS[@]} )); then label=$(lan_host_label "$i"); else label="${addrs[i]}"; fi
                labels+=("$label|${addrs[i]}")
                [[ " ${UI_HOSTS[*]} " == *" ${addrs[i]} "* ]] && selected+=("$label")
            done
            ui_screen "hosts" "${intro[@]}"
            picked=$(ui_gum choose --no-limit --label-delimiter "|" --header "" \
                --selected "$(IFS=,; echo "${selected[*]}")" "${labels[@]}") || return
            mapfile -t UI_HOSTS < <(grep -vx '' <<< "$picked")
        fi
        ui_more_hosts && return 0
        # esc on "more": back to the picker, or out when there is nothing to pick from
        (( ${#addrs[@]} )) || return 1
    done
}

# ui_more_hosts - the second screen: add machines that were not found, by their address
# Returns: 0 = continue with at least one machine, 1 = esc
ui_more_hosts() {
    local add="＋ add a machine by its address" pick hint="Machines that were not found can be added by their address."
    while true; do
        ui_screen "hosts › more" "Installing on: ${UI_HOSTS[*]:-no machine yet}" "" "$hint"
        pick=$(ui_gum choose --header "add more machines?" "✔ continue" "$add") || return 1
        if [[ "$pick" == "$add" ]]; then
            ui_add_host
            hint="Machines that were not found can be added by their address."
        elif (( ${#UI_HOSTS[@]} )); then
            return 0
        else
            hint=$("$GUM" style --foreground "$UI_WARN" "⚠️ add or pick at least one machine")
        fi
    done
}

# ui_add_host - type the address of one more machine, it is selected then
ui_add_host() {
    local addr hint="The IPv4 address of the machine, e.g. 192.168.1.20"
    while true; do
        ui_screen "hosts › add" "$hint"
        addr=$(ui_gum input --header "address" --placeholder "192.168.1.20") || return 0
        addr="${addr// /}"
        [[ -n "$addr" ]] || return 0
        if [[ "$addr" =~ $IP_PATTERN ]]; then
            [[ " ${LAN_ADDRS[*]} ${UI_TYPED[*]} " == *" $addr "* ]] || UI_TYPED+=("$addr")
            [[ " ${UI_HOSTS[*]} " == *" $addr "* ]] || UI_HOSTS+=("$addr")
            return 0
        fi
        hint=$("$GUM" style --foreground "$UI_WARN" "⚠️ $addr is not an IPv4 address")
    done
}

# ui_load_host - the answers of a host: from the plan when it was set up before (back), nothing selected otherwise
ui_load_host() {
    local addr="$1" host
    host=$(jq -c --arg a "$addr" '.[] | select(.addr == $a)' <<< "$UI_PLAN_JSON")
    parse_host_config "${host:-$(jq -nc --arg a "$addr" '{addr: $a}')}"
}

# ui_fill_defaults - every empty setting gets its default (a host from the plan only has the ones it uses)
ui_fill_defaults() {
    : "${HUB_PORT:=$HUB_PORT_DEFAULT}" "${SIGNUP_MODE:=$SIGNUP_MODE_DEFAULT}"
    : "${HUB_MAINTENANCE_START:=$HUB_MAINTENANCE_START_DEFAULT}" "${HUB_MAINTENANCE_END:=$HUB_MAINTENANCE_END_DEFAULT}"
    : "${HUB_MAINTENANCE_BATCH:=$HUB_MAINTENANCE_BATCH_DEFAULT}" "${HUB_MAINTENANCE_INTERVAL:=$HUB_MAINTENANCE_INTERVAL_DEFAULT}"
    : "${HUB_MAINTENANCE_SMALL_BATCH:=$HUB_MAINTENANCE_SMALL_BATCH_DEFAULT}"
    : "${HUB_TASKS_MAX:=$HUB_TASKS_MAX_DEFAULT}" "${HUB_TASKS_MIN_INTERVAL:=$HUB_TASKS_MIN_INTERVAL_DEFAULT}"
    : "${HUB_SECRET_KEY:=$(new_secret_key)}" "${HUB_FILE_SHARE:=$HUB_FILE_SHARE_DEFAULT}"
    : "${HUB_FILE_SHARE_EXCLUDE:=$HUB_FILE_SHARE_EXCLUDE_DEFAULT}" "${HUB_SMB_PORT:=$HUB_SMB_PORT_DEFAULT}"
    : "${HUB_MEILISEARCH_PORT:=$HUB_MEILISEARCH_PORT_DEFAULT}"
    : "${NODE_PORT:=$NODE_PORT_DEFAULT}" "${HOST_MODELS_DIR:=$HOST_MODELS_DIR_DEFAULT}"
    : "${INSTALL_LLAMA_MODEL:=$LLAMA_SERVER_MODEL_DEFAULT}" "${LLAMA_SERVER_PORT:=$LLAMA_SERVER_PORT_DEFAULT}"
    : "${STT_WORKERS:=$STT_WORKERS_DEFAULT}"
    : "${SURVEILLANCE_HUB_HOST:=$SURVEILLANCE_HUB_HOST_DEFAULT}" "${SURVEILLANCE_HUB_PORT:=$SURVEILLANCE_HUB_PORT_DEFAULT}"
}

ui_hub_fields() {
    echo "HUB_PORT|Port|text|PORT_PATTERN"
    echo "SIGNUP_MODE|Signup|choice|invite open"
    echo "HUB_SECRET_KEY|Secret key|key|SECRET_KEY_PATTERN||at least 32 characters of A-Z a-z 0-9 . _ ~ + / = -"
    echo "HUB_NOMAD_URL|NOMAD|text|URL_PATTERN|nomad|an address like http://192.168.1.20:8080"
    echo "HUB_MEILISEARCH_PORT|Meilisearch port|text|PORT_PATTERN||optional, on the NOMAD host, $HUB_MEILISEARCH_PORT_DEFAULT unless Meilisearch runs on another port"
    echo "HUB_FILE_SHARE|Network drive|choice|none webdav smb|file_share"
    if [[ "$HUB_FILE_SHARE" != none ]]; then
        echo "HUB_FILE_SHARE_EXCLUDE|Not shared|text|NAMES_PATTERN||names separated by commas"
    fi
    if [[ "$HUB_FILE_SHARE" == smb ]]; then
        echo "HUB_SMB_PORT|SMB port|text|PORT_PATTERN"
    fi
    echo "HUB_MAINTENANCE_START|Nightly maintenance from|text|HHMM_PATTERN"
    echo "HUB_MAINTENANCE_END|Nightly maintenance until|text|HHMM_PATTERN"
    echo "HUB_MAINTENANCE_BATCH|Maintenance items per night|text|NUMBER_PATTERN"
    echo "HUB_MAINTENANCE_INTERVAL|Daytime maintenance every (min)|text|NUMBER_PATTERN"
    echo "HUB_MAINTENANCE_SMALL_BATCH|Items per daytime run|text|NUMBER_PATTERN"
    echo "HUB_TASKS_MAX|Open tasks per user|text|NUMBER_PATTERN"
    echo "HUB_TASKS_MIN_INTERVAL|Tasks repeat at most every (min)|text|POSITIVE_PATTERN"
}

ui_node_fields() {
    echo "NODE_PORT|Port|text|PORT_PATTERN"
    echo "HOST_MODELS_DIR|Models folder|text|PATH_PATTERN||a folder like $HOST_MODELS_DIR_DEFAULT"
    if $INSTALL_LLAMA; then
        echo "-|LLM"
        echo "INSTALL_LLAMA_MODEL|Model|model||llm"
        echo "LLAMA_SERVER_PORT|Port|text|PORT_PATTERN"
    fi
    if $INSTALL_TTS; then
        echo "-|TTS"
        echo "TTS_MODEL|Model|choice|chatterbox_multilingual chatterbox"
    fi
    if $INSTALL_STT; then
        echo "-|STT"
        echo "STT_WORKERS|Parallel workers|text|POSITIVE_PATTERN"
    fi
    if $INSTALL_INSTRUCT; then
        echo "-|Instruct LLM"
        echo "INSTALL_INSTRUCT_MODEL|Model|model||instruct"
        echo "INSTRUCT_SERVER_PORT|Port|text|PORT_PATTERN"
    fi
}

ui_hf_token_fields() {
    echo "HF_TOKEN|Hugging Face token|secret|HF_TOKEN_PATTERN|hf_token|a token has only A-Z a-z 0-9 _ -"
}

ui_surveillance_fields() {
    echo "SURVEILLANCE_HUB_HOST|Hub host name or IP|text|HOST_NAME_PATTERN"
    echo "SURVEILLANCE_HUB_PORT|Hub port|text|PORT_PATTERN"
}

ui_cloudflare_fields() {
    echo "UI_CLOUDFLARE_ADDR|Cloudflare node IP|text|IP_PATTERN||an IPv4 address like 192.168.1.20"
    echo "UI_CLOUDFLARE_TOKEN|Tunnel token|secret|TOKEN_PATTERN"
}

# ui_host_step - one screen of a host. Returns: 0 = next, 1 = back, 2 = not selected (skipped)
# Usage: ui_host_step features|hub|services|node|surveillance   (UI_WHERE: the host's title bar)
ui_host_step() {
    local holder pick
    ui_fill_defaults
    case "$1" in
        features)
            ui_pick_flags "$UI_WHERE › features" "INSTALL_HUB|Hub|hub" "INSTALL_NODE|Node|node" \
                "INSTALL_CHAT|Chat client|chat" "INSTALL_SURVEILLANCE|Surveillance client|surveillance" ;;
        hub)
            $INSTALL_HUB || return 2
            ui_form "$UI_WHERE › hub" ui_hub_fields "$(service_hint_text hub)" "" \
                "$(ui_hint NOMAD nomad)" "$(ui_hint "Network drive" file_share)" || return 1
            # smb on a port the LAN scan found in use: back to the hub screen, or stop
            while [[ "$HUB_FILE_SHARE" == smb ]] && holder=$(smb_conflict "$UI_HOST_ADDR" "${HUB_SMB_PORT:-$HUB_SMB_PORT_DEFAULT}"); do
                ui_screen "$UI_WHERE › hub › Network drive" \
                    "⚠️ SMB port ${HUB_SMB_PORT:-$HUB_SMB_PORT_DEFAULT} on $UI_HOST_ADDR is already used by $holder, the smb service can't start there" \
                    "stop it there (e.g. sudo systemctl disable --now smbd nmbd), or use another share or SMB port"
                pick=$(ui_gum choose --header "smb on this port?" "✎ choose another share or SMB port" \
                    "continue anyway" "✖ stop the installation") || pick=stop
                case "$pick" in
                    ✎*) ui_form "$UI_WHERE › hub" ui_hub_fields "$(service_hint_text hub)" "" \
                            "$(ui_hint NOMAD nomad)" "$(ui_hint "Network drive" file_share)" || return 1 ;;
                    continue*) SMB_CONFLICT_OK["$UI_HOST_ADDR:${HUB_SMB_PORT:-$HUB_SMB_PORT_DEFAULT}"]=1; return 0 ;;
                    *) echo "⚠️ Warning: installation stopped, free the SMB port on $UI_HOST_ADDR and start again"; exit 0 ;;
                esac
            done ;;
        services)
            $INSTALL_NODE || return 2
            ui_pick_flags "$UI_WHERE › node › services" "${UI_NODE_SERVICES[@]}" ;;
        node)
            $INSTALL_NODE || return 2
            ui_form "$UI_WHERE › node › settings" ui_node_fields ;;
        surveillance)
            $INSTALL_SURVEILLANCE || return 2
            ui_form "$UI_WHERE › surveillance" ui_surveillance_fields "$(service_hint_text surveillance)" ;;
    esac
}

# ui_steps - screens one after another: a step returns 0 = next, 1 = back, 2 = skipped (goes on in the same direction)
# Usage: ui_steps <step function> <step>...   Returns: 1 = back from the first screen
ui_steps() {
    local fn="$1" k=0 dir=1 rc
    shift
    local steps=("$@")
    while (( k < ${#steps[@]} )); do
        if (( k < 0 )); then return 1; fi
        rc=0
        "$fn" "${steps[k]}" || rc=$?
        case $rc in
            0) dir=1 ;;
            1) dir=-1 ;;
        esac
        k=$(( k + dir ))
    done
}

# ui_host - the screens of one host: its features, then the settings of each, saved in the plan
# Usage: ui_host <addr>   Returns: 1 = back from its first screen
ui_host() {
    local addr="$1" host_json
    UI_WHERE="host $(ui_host_title "$addr")"
    UI_HOST_ADDR="$addr"
    ui_load_host "$addr"
    ui_steps ui_host_step features hub services node surveillance || return 1

    # the form values the config writes differently
    [[ "$HUB_SECRET_KEY" != none ]] || HUB_SECRET_KEY=""
    HUB_NOMAD_URL=$(nomad_base_url "$HUB_NOMAD_URL")
    if [[ "$HUB_FILE_SHARE" == none ]]; then HUB_FILE_SHARE_EXCLUDE=""; else HUB_FILE_SHARE_EXCLUDE=$(names_list "$HUB_FILE_SHARE_EXCLUDE"); fi
    [[ "$HUB_FILE_SHARE" == smb ]] || HUB_SMB_PORT=""
    if $INSTALL_LLAMA; then llama_server_defaults "$INSTALL_LLAMA_MODEL"; fi

    host_json=$(host_json_from_selection "$addr")
    UI_PLAN_JSON=$(jq -c --argjson h "$host_json" '[.[] | select(.addr != $h.addr)] + [$h]' <<< "$UI_PLAN_JSON")
}

# ui_hf_token - its own screen after the hosts, when a node downloads an LLM: one Hugging Face token for all nodes (HF_TOKEN)
# Returns: 1 = back, 2 = no node with an LLM (skipped)
ui_hf_token() {
    jq -e 'any(.[].node.services[]?; .type == "text_to_text" or .type == "text_to_instruct")' <<< "$HOSTS_JSON" >/dev/null \
        || return 2
    HF_TOKEN="$UI_HF_TOKEN"
    ui_form "Hugging Face" ui_hf_token_fields "$(service_hint_text hf_token)" || return 1
    [[ "$HF_TOKEN" != none ]] || HF_TOKEN=""
    UI_HF_TOKEN="$HF_TOKEN"
}

# ui_extras_step - one screen of the extras after the hosts, like ui_host_step
ui_extras_step() {
    case "$1" in
        hf_token)
            ui_hf_token ;;
        pick)
            ui_pick_flags "extras" "UI_CLOUDFLARE|Cloudflare tunnel|cloudflare" "UI_USERS|Default users|users" \
                "CHAT_APK|Android APK|apk" ;;
        cloudflare)
            $UI_CLOUDFLARE || return 2
            ui_form "extras › cloudflare" ui_cloudflare_fields "$(service_hint_text cloudflare)" ;;
        users)
            $UI_USERS || return 2
            ui_users ;;
    esac
}

# ui_users - the default users: the list, add one or start over
ui_users() {
    local list pick name email
    while true; do
        list=$(jq -r '.[] | .name + (if .email then "  <" + .email + ">" else "" end)' <<< "$UI_USER_LIST")
        ui_screen "extras › default users" "${list:-no users yet}"
        pick=$(ui_gum choose --header "default users" "✔ continue" "＋ add a user" "✕ remove all") || return
        case "$pick" in
            "✔ continue") return 0 ;;
            "✕ remove all") UI_USER_LIST='[]' ;;
            *)
                ui_screen "extras › default users › add"
                name=$(ui_gum input --header "user name" --placeholder "e.g. martin") || continue
                [[ -n "$name" ]] || continue
                email=$(ui_gum input --header "email of $name (optional)") || continue
                UI_USER_LIST=$(users_add "$UI_USER_LIST" "$name" "$email") ;;
        esac
    done
}

# ui_setup - the gum screens: hosts, the screens of every host, the extras. esc goes back through all of them,
# the answers stay (UI_PLAN_JSON), so the summary's "back" starts at the extras again
# Usage: ui_setup [hosts|extras]   (the first screen)
# Sets: HOSTS_JSON, CLOUDFLARE_JSON, USERS_JSON, CHAT_APK
ui_setup() {
    local step="${1:-hosts}" i
    : "${UI_PLAN_JSON:=[]}" "${UI_USER_LIST:=[]}" "${UI_CLOUDFLARE:=false}" "${UI_USERS:=false}" "${CHAT_APK:=false}"
    if [[ ! -v UI_HF_TOKEN ]]; then
        # the first time: the token of the config of the last install
        local config="$WORKING_DIR/rueckgrat/config/infrastructure.json"
        UI_HF_TOKEN=""
        [[ ! -f "$config" ]] || UI_HF_TOKEN=$(config_hf_token "$(cat "$config")")
    fi
    : "${UI_CLOUDFLARE_ADDR:=}" "${UI_CLOUDFLARE_TOKEN:=}"
    [[ -v UI_HOSTS ]] || UI_HOSTS=()
    [[ -v UI_TYPED ]] || UI_TYPED=()
    i=$(( ${#UI_HOSTS[@]} - 1 ))
    while [[ "$step" != finished ]]; do
        case "$step" in
            hosts)
                if ui_select_hosts; then step=host; i=0; fi ;;
            host)
                if (( i < 0 )); then step=hosts
                elif (( i >= ${#UI_HOSTS[@]} )); then step=extras
                elif ui_host "${UI_HOSTS[i]}"; then i=$(( i + 1 ))
                else i=$(( i - 1 )); fi ;;
            extras)
                HOSTS_JSON=$(jq -c '. as $plan | [$ARGS.positional[] as $a | $plan[] | select(.addr == $a)]' \
                    --args "${UI_HOSTS[@]}" <<< "$UI_PLAN_JSON")
                if ui_steps ui_extras_step hf_token pick cloudflare users; then step=finished
                else step=host; i=$(( ${#UI_HOSTS[@]} - 1 )); fi ;;
        esac
    done

    CLOUDFLARE_JSON='{"enabled": false}'
    if $UI_CLOUDFLARE; then
        [[ "$UI_CLOUDFLARE_TOKEN" != none ]] || UI_CLOUDFLARE_TOKEN=""
        CLOUDFLARE_JSON=$(cloudflare_json "$HOSTS_JSON" "$UI_CLOUDFLARE_ADDR" "$UI_CLOUDFLARE_TOKEN")
    fi
    USERS_JSON='[]'
    if $UI_USERS; then USERS_JSON="$UI_USER_LIST"; fi
    HF_TOKEN="$UI_HF_TOKEN"
    jq -e 'any(.[].node.services[]?; .type == "text_to_text" or .type == "text_to_instruct")' <<< "$HOSTS_JSON" >/dev/null \
        || HF_TOKEN=""
}

# ui_summary - the plan of the config file: a box per host, the extras and warnings
ui_summary() {
    local addr contents=() content width=0 boxes=() joined users warning
    # after the forms a fresh screen, with -c or -y the boxes follow the setup configuration section
    if $GUM_UI && [[ -z "$CONFIG_ARG" ]]; then ui_screen "summary"; else echo ""; fi
    while IFS= read -r addr; do
        contents+=("$("$GUM" style --bold --foreground "$UI_ACCENT" "$(ui_host_title "$addr")")"$'\n'"$(format_host "$addr" | tail -n +3)")
    done < <(jq -r '.hosts[].addr' "$CONFIG_FILE")
    # all boxes as wide as the widest, so their right edges line up
    for content in "${contents[@]}"; do
        (( $(sed 's/\x1b\[[0-9;]*m//g' <<< "$content" | wc -L) > width )) && width=$(sed 's/\x1b\[[0-9;]*m//g' <<< "$content" | wc -L)
    done
    for content in "${contents[@]}"; do
        boxes+=("$("$GUM" style --border rounded --border-foreground "$UI_MUTED" --padding "0 1" --margin "0 1 0 0" \
            --width $(( width + 4 )) "$content")")
    done
    if (( ${#boxes[@]} )); then
        joined=$("$GUM" join --horizontal "${boxes[@]}")
        if (( $(sed 's/\x1b\[[0-9;]*m//g' <<< "$joined" | wc -L) + 2 > $(tput cols 2>/dev/null || echo 80) )); then
            joined=$("$GUM" join --vertical "${boxes[@]}")
        fi
        "$GUM" style --padding "0 0 0 2" "$joined"
    fi
    users=$(jq -r '[.users[].name] | join(", ")' "$CONFIG_FILE")
    "$GUM" style --padding "1 2 0 2" "$(format_extras)" "Default users: ${users:-[⚫]}"
    warning=$(llm_warning "$(jq -c '.hosts' "$CONFIG_FILE")")
    if [[ -n "$warning" ]]; then "$GUM" style --foreground "$UI_WARN" --padding "0 2" "$warning"; fi
    if jq -e '.cloudflare.enabled != true' "$CONFIG_FILE" >/dev/null && [[ "${UI_CLOUDFLARE:-false}" == true ]]; then
        "$GUM" style --foreground "$UI_WARN" --padding "0 2" "⚠️ Cloudflare needs a hub, the node's IP and a tunnel token"
    fi
    # a config from -c was already shown as saved under Setup configuration, a new one only here
    [[ -n "$CONFIG_ARG" ]] || print_config_file_hint
    echo ""
}

# ui_confirm - the summary: install, back to the extras (the answers stay) or cancel
ui_confirm() {
    local choice back=Back
    local choices=(Install Back Cancel)
    # a plan from -c has no screens to go back to: Install or Cancel, esc cancels
    if [[ -n "$CONFIG_ARG" ]]; then choices=(Install Cancel); back=Cancel; fi
    while true; do
        ui_summary
        choice=$(ui_gum choose --header "install this plan?" "${choices[@]}") || choice=$back
        case "$choice" in
            Install)
                return 0 ;;
            Cancel)
                echo "⚠️ Warning: Aborted by user"
                exit 0 ;;
            Back)
                ui_setup extras
                write_plan_config ;;
        esac
    done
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
        info_line "   fetch allow  $HUB_FETCH_ALLOW"
    fi
    # optional: where Project NOMAD runs (offline library and map). not in the config -> .env is left alone,
    # the hub management (offline nomad) can set it later
    if [[ -n "${HUB_NOMAD_URL:-}" ]]; then
        set_env_value NOMAD_URL "$HUB_NOMAD_URL"
        info_line "   nomad        $HUB_NOMAD_URL"
    fi
    # optional: the Meilisearch port on the NOMAD host (8600 unless the config says otherwise). written whenever NOMAD
    # is, so a port back at 8600 replaces an earlier one. without NOMAD in the config -> .env is left alone
    if [[ -n "${HUB_NOMAD_URL:-}" ]]; then
        set_env_value NOMAD_MEILISEARCH_PORT "${HUB_MEILISEARCH_PORT:-$HUB_MEILISEARCH_PORT_DEFAULT}"
        info_line "   meilisearch  port ${HUB_MEILISEARCH_PORT:-$HUB_MEILISEARCH_PORT_DEFAULT} on the NOMAD host"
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
    info_line "   file share   $( [[ "$file_share" != none ]] && echo "$file_share (not shared: ${HUB_FILE_SHARE_EXCLUDE:-$HUB_FILE_SHARE_EXCLUDE_DEFAULT})" || echo none )"
    if [[ "$file_share" == smb ]]; then
        info_line "   smb port     ${HUB_SMB_PORT:-$HUB_SMB_PORT_DEFAULT}"
    fi

    set_env_value HUB_MAINTENANCE_START "${HUB_MAINTENANCE_START:-$HUB_MAINTENANCE_START_DEFAULT}"
    set_env_value HUB_MAINTENANCE_END "${HUB_MAINTENANCE_END:-$HUB_MAINTENANCE_END_DEFAULT}"
    set_env_value HUB_MAINTENANCE_BATCH "${HUB_MAINTENANCE_BATCH:-$HUB_MAINTENANCE_BATCH_DEFAULT}"
    set_env_value HUB_MAINTENANCE_INTERVAL "${HUB_MAINTENANCE_INTERVAL:-$HUB_MAINTENANCE_INTERVAL_DEFAULT}"
    set_env_value HUB_MAINTENANCE_SMALL_BATCH "${HUB_MAINTENANCE_SMALL_BATCH:-$HUB_MAINTENANCE_SMALL_BATCH_DEFAULT}"
    set_env_value HUB_TASKS_MAX "${HUB_TASKS_MAX:-$HUB_TASKS_MAX_DEFAULT}"
    set_env_value HUB_TASKS_MIN_INTERVAL "${HUB_TASKS_MIN_INTERVAL:-$HUB_TASKS_MIN_INTERVAL_DEFAULT}"

    info_line "   signup mode  ${SIGNUP_MODE:-$SIGNUP_MODE_DEFAULT}"
    info_line "   maintenance  ${HUB_MAINTENANCE_START:-$HUB_MAINTENANCE_START_DEFAULT}-${HUB_MAINTENANCE_END:-$HUB_MAINTENANCE_END_DEFAULT}" \
           "${HUB_MAINTENANCE_BATCH:-$HUB_MAINTENANCE_BATCH_DEFAULT} items, every ${HUB_MAINTENANCE_INTERVAL:-$HUB_MAINTENANCE_INTERVAL_DEFAULT} min" \
           "${HUB_MAINTENANCE_SMALL_BATCH:-$HUB_MAINTENANCE_SMALL_BATCH_DEFAULT} items"
    info_line "   tasks        ${HUB_TASKS_MAX:-$HUB_TASKS_MAX_DEFAULT} per user, repeating at most every ${HUB_TASKS_MIN_INTERVAL:-$HUB_TASKS_MIN_INTERVAL_DEFAULT} min"
    info_line "   port         ${HUB_PORT:-$HUB_PORT_DEFAULT}"
    info_line "   secret key   $( [[ -n "${HUB_SECRET_KEY:-}" ]] && echo "from config (${#HUB_SECRET_KEY} characters)" || echo "not in config" )"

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
# the "users" from the config one by one in the hub container.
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
        # like the former hub management "user create NAME --nsfw --cameras --surveillance": an empty password (hashed)
        # and the default contact a signup gets (#279), its profile image made here
        docker exec -i rueckgrat_hub python - "$name" <<'PY' \
            || echo "⚠️ Warning: could not create user $name"
import asyncio
import sys

from argon2 import PasswordHasher

from app.utils.db import ChatDB
from app.utils.default_contact import DefaultContact
from app.utils.infrastructure import Infrastructure

name = sys.argv[1]
db = ChatDB("/hub/db/chat.db")
user_id = db.create_user(name, PasswordHasher().hash(""), nsfw_allowed=True, cameras_allowed=True,
                         surveillance_allowed=True)
if user_id is None:
    print(f"user {name} already exists")
else:
    infrastructure = Infrastructure()
    asyncio.run(infrastructure.connect_nodes(connect=False))   # image generation goes over http
    DefaultContact(db, infrastructure).add_to(user_id)
    print(f"created user {name} (id {user_id})")
PY
    done
}

# caddy_cert_san - the subjectAltName of the caddy certificate: the names caddy serves (rueckgrat.hub, localhost),
# 127.0.0.1 and the hub's address from the plan, as IP: or DNS: depending on whether it is an address
# Usage: caddy_cert_san
caddy_cert_san() {
    local san="DNS:rueckgrat.hub,DNS:localhost,IP:127.0.0.1" addr=""
    if [[ -f "${CONFIG_FILE:-}" ]]; then
        addr=$(jq -r '[.hosts[]? | select(.hub != null) | .addr] | first // empty' "$CONFIG_FILE" 2>/dev/null || true)
    fi
    if [[ -z "$addr" && -n "${LOCAL_CONFIG:-}${HOST_CONFIG:-}" ]]; then
        addr=$(jq -r 'select(.hub != null) | .addr // empty' <<< "${LOCAL_CONFIG:-$HOST_CONFIG}" 2>/dev/null || true)
    fi
    addr="${addr#*@}"
    if [[ "$addr" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ || "$addr" == *:* ]]; then
        [[ "$addr" == 127.0.0.1 ]] || san+=",IP:$addr"
    elif [[ -n "$addr" && "$addr" != rueckgrat.hub && "$addr" != localhost ]]; then
        san+=",DNS:$addr"
    fi
    echo "$san"
}

# gen_caddy_cert - generate caddy certificate
# Usage: gen_caddy_cert
# No arguments
gen_caddy_cert() {
    print_section
    [[ -n "${GUM:-}" ]] || echo "🔑 handling caddy certificate..."
    [[ -n "${GUM:-}" ]] || echo ""
    CADDY_DIR="$WORKING_DIR/rueckgrat/caddy"
    mkdir -p "$CADDY_DIR"

    CADDY_KEY="$CADDY_DIR/rueckgrat-caddy.key"
    CADDY_CERT="$CADDY_DIR/rueckgrat-caddy.cert"

    if [ -n "$KEY_FILE" ] && [ -n "$CERT_FILE" ]; then
        cp $KEY_FILE $CADDY_KEY
        cp $CERT_FILE $CADDY_CERT
        status_line "🔑 Using provided caddy key/cert pair"
    else
        if [ ! -f "$CADDY_KEY" ] || [ ! -f "$CADDY_CERT" ]; then
            openssl req -x509 -nodes -days 365 -newkey rsa:2048 \
            -keyout "$CADDY_KEY" -out "$CADDY_CERT" -subj "/CN=rueckgrat.hub" \
            -addext "subjectAltName = $(caddy_cert_san)"
            status_line "🔑 Generated new caddy key/cert pair"
        else
            status_line "🔑 Using existing caddy key/cert pair"
        fi
    fi

    echo ""
    if [[ -n "${GUM:-}" ]]; then
        "$GUM" style --padding "0 0 0 2" "$(info_line "key            $CADDY_KEY")" "$(info_line "crt            $CADDY_CERT")"
    else
        info_line key "$CADDY_KEY"
        info_line crt "$CADDY_CERT"
    fi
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

    info_line "   port        ${NODE_PORT:-$NODE_PORT_DEFAULT}"
    [ "$INSTALL_TTS" = true ] && info_line "   tts_model   ${TTS_MODEL:-chatterbox}"
    [ "$INSTALL_STT" = true ] && info_line "   stt_workers ${STT_WORKERS:-$STT_WORKERS_DEFAULT}"
    info_line "   hf token    $( [[ -n "${HF_TOKEN:-}" ]] && echo "from config (${#HF_TOKEN} characters)" || echo "not in config" )"
    info_line "   vendor      ${GPU_VENDOR:-cpu}"
    info_line "   backend     ${TORCH_BACKEND:-cpu}"
    info_line "   cuda_index  ${TORCH_CUDA_INDEX:-n/a}"
    info_line "   compose     ${COMPOSE_FILES[*]}"
    info_line "   build_args  ${BUILD_ARGS[*]:-none}"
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

    info_line "   hub          rueckgrat.hub -> $hub_addr"
    info_line "   port         ${CLOUDFLARE_HUB_PORT:-$HUB_PORT_DEFAULT}"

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
    install_dependencies python3 python3-venv alsa-utils libportaudio2 portaudio19-dev libmpv2 libgstreamer-plugins-base1.0-0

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
    install_dependencies python3 python3-venv "${pkgs[@]}"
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

# build_version - #285 the release of the clients built now: the newest "x.y.z" heading of changelog.md, 0.0.0 without
# Usage: build_version
build_version() {
    local version
    version="$(awk '/^[0-9]+\.[0-9]+\.[0-9]+$/ {print; exit}' "$WORKING_DIR/changelog.md" 2>/dev/null || true)"
    echo "${version:-0.0.0}"
}

# build_code - #285 the build number of the clients built now: the commits up to HEAD, so it grows with every commit
# of the branch (Android's versionCode, the self-update installs a build with a higher one). 0 outside a git checkout
# Usage: build_code
build_code() {
    git -C "$WORKING_DIR" rev-list --count HEAD 2>/dev/null || echo 0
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
    for pkg in python3 python3-venv "$@"; do
        eval "${pkg_check[$pkg]:-command -v $pkg &> /dev/null}" || missing=true
    done
    if $missing; then get_sudo_user; fi
    install_dependencies python3 python3-venv "$@"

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

    # #285 which build this is and the key the update manifest is signed with: the app updates itself to a build with a
    # higher code from the hub (ClientUpdate), and only from a manifest this key signed
    printf '{"version": "%s", "code": %s, "hash": "%s"}\n' "$(build_version)" "$(build_code)" \
        "$(git -C "$WORKING_DIR" rev-parse --short HEAD 2>/dev/null)" > "$app_dir/assets/build.json"

    # same venv as the native client; chat's requirements_desktop.txt and the surveillance's requirements.txt bring the flet CLI
    local requirements="$app_dir/requirements_desktop.txt"
    [[ -f "$requirements" ]] || requirements="$app_dir/requirements.txt"
    [ -x "$app_dir/.venv/bin/python" ] || { rm -rf "$app_dir/.venv"; python3 -m venv "$app_dir/.venv"; }
    # pip resolves "-e ../client_common" against the working directory, not the requirements file
    if ! (cd "$app_dir" && .venv/bin/python -m pip install -r "$requirements"); then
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

    # -y: let flet install Flutter/JDK/Android SDK without asking, otherwise flet asks itself.
    # #285 the build number is Android's versionCode: an update needs a higher one
    local flet_args=(build apk --build-number "$(build_code)" --build-version "$(build_version)")
    if $YES; then flet_args+=(--yes); fi

    # #285 every build signed with the same key, Android installs an update only with the key of the installed app:
    # the debug key Flutter made on this machine (back it up), or the one the environment names (CI: a secret)
    local keystore="${FLET_ANDROID_SIGNING_KEY_STORE:-$HOME/.android/debug.keystore}" sign_env=()
    if [[ -f "$keystore" ]]; then
        sign_env=(FLET_ANDROID_SIGNING_KEY_STORE="$keystore"
                  FLET_ANDROID_SIGNING_KEY_STORE_PASSWORD="${FLET_ANDROID_SIGNING_KEY_STORE_PASSWORD:-android}"
                  FLET_ANDROID_SIGNING_KEY_PASSWORD="${FLET_ANDROID_SIGNING_KEY_PASSWORD:-android}"
                  FLET_ANDROID_SIGNING_KEY_ALIAS="${FLET_ANDROID_SIGNING_KEY_ALIAS:-androiddebugkey}")
    else
        echo "⚠️ Warning: no signing key at $keystore, Flutter makes a new one: phones with an older build need a reinstall"
    fi

    if ! { .venv/bin/flet clean && env "${sign_env[@]}" .venv/bin/flet "${flet_args[@]}"; }; then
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
    # #285 for the phones' self-update from the release (an apk that was built is never a failure of the build)
    update_entry chat android apk "$apk_dest" || echo "⚠️ Warning: no update entry for $apk_dest"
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

# update_entry - #285 a client build in the update entry of its release, dist/rueckgrat-<app>-update-<platform>.json,
# which the release workflow attaches next to the build: the apps find their newer build there (ClientUpdate). the same
# build adds its kind (the deb, rpm, ... of one linux build), another build starts the entry anew
# {"<app>": {"<platform>": {"version", "code", "files": {"<kind>": {"file", "sha256", "size"}}}}}
# Usage: update_entry APP PLATFORM KIND FILE
# Args:
#   PLATFORM - android, linux-x86_64 or linux-aarch64 (windows: scripts/windows_installer.ps1)
#   KIND - apk, deb, rpm, archlinux, tar.gz or AppImage
# Returns: 1 if the entry could not be written
update_entry() {
    local app="$1" platform="$2" kind="$3" file="$4" sha size
    local entry="$WORKING_DIR/dist/rueckgrat-$app-update-$platform.json"
    if ! command -v jq &> /dev/null; then
        get_sudo_user
        install_dependencies jq
    fi
    sha="$(sha256sum "$file" | cut -d' ' -f1)"
    size="$(stat -c %s "$file")"
    [[ -s "$entry" ]] || echo '{}' > "$entry"
    jq --arg app "$app" --arg platform "$platform" --arg kind "$kind" --arg version "$(build_version)" \
        --argjson code "$(build_code)" --arg file "$(basename "$file")" --arg sha "$sha" --argjson size "$size" '
        (.[$app][$platform] // {}) as $old
        | .[$app][$platform] = {version: $version, code: $code,
            files: ((if $old.code == $code then $old.files else {} end) + {($kind): {file: $file, sha256: $sha, size: $size}})}' \
        "$entry" > "$entry.new" || { rm -f "$entry.new"; return 1; }
    mv -f "$entry.new" "$entry"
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
    version="$(build_version)"
    local cache="${XDG_CACHE_HOME:-$HOME/.cache}/rueckgrat"

    prepare_flet_build "$app" "🐧 $app linux packages..." curl ninja-build libgtk-3-dev clang cmake pkg-config "${build_tools[@]}" || return 1

    # the packages are made from a fresh flet build, like the apk
    pushd "$app_dir" > /dev/null
    local flet_args=(build linux --build-number "$(build_code)" --build-version "$version")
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
            update_entry "$app" "linux-$cpu" "$ext" "$file" || ok=false
        else
            echo "❌ Error: nfpm could not build the $ext package"
            ok=false
        fi
    done

    # for every other distro: unpack anywhere and run ./<app>, share/ holds the desktop entry and icons
    if tar --owner=0 --group=0 --transform "s,^linux,$pkg," -czf "$dest.tar.gz" -C "$app_dir/build" linux; then
        echo "✅ tar.gz: $dest.tar.gz"
        update_entry "$app" "linux-$cpu" tar.gz "$dest.tar.gz" || ok=false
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
            update_entry "$app" "linux-$cpu" AppImage "$dest.AppImage" || ok=false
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
    HUB_MEILISEARCH_PORT=""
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
        HUB_MEILISEARCH_PORT=$(echo "$host_config" | jq -r '.hub.meilisearch_port // empty')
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

        local item type reg
        while IFS= read -r item; do
            [[ -z "$item" ]] && continue
            type=$(echo "$item" | jq -r '.type')
            if [[ "$type" == "text_to_text" ]]; then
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
            if [[ "$type" == "text_to_image" ]]; then
                INSTALL_IMAGE_GEN=true
            fi
            if [[ "$type" == "text_to_speech" ]]; then
                INSTALL_TTS=true
                # configs from before this option have no "model" -> chatterbox (English)
                TTS_MODEL=$(echo "$item" | jq -r '.model // "chatterbox"')
                if [[ "$TTS_MODEL" != "chatterbox" && "$TTS_MODEL" != "chatterbox_multilingual" ]]; then
                    echo "⚠️ Warning: unknown tts model $TTS_MODEL, using chatterbox" >&2
                    TTS_MODEL="chatterbox_multilingual"
                fi
            fi
            if [[ "$type" == "speech_to_text" ]]; then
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
            if [[ "$type" == "text_to_image" ]]; then
                INSTALL_IMAGE_GEN=true
            fi
            if [[ "$type" == "text_to_speech" ]]; then
                INSTALL_TTS=true
            fi
            if [[ "$type" == "speech_to_text" ]]; then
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
                                                     | if .node.hf_token then .node.hf_token = "******" else . end
                                                     | if .hf_token then .hf_token = "******" else . end')"
    REGISTRY_JSON="$(pwd)/rueckgrat/node/data/registry.json"
    [[ -f "$REGISTRY_JSON" ]] || { echo "❌ Error: registry file missing at $REGISTRY_JSON"; exit 1; }

    parse_host_config "$host_config"
    # the Hugging Face token of the plan: top-level in the config, which is copied to every host (old configs: the node's)
    local config="$(pwd)/rueckgrat/config/infrastructure.json"
    [[ ! -f "$config" ]] || HF_TOKEN=$(config_hf_token "$(cat "$config")")
    [[ -n "$HF_TOKEN" ]] || HF_TOKEN=$(config_hf_token "$host_config")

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
        [[ -n "$progress" ]] && echo "🏠 Preparing $host_addr $progress..." && echo "nothing to do"
        return 0
    fi

    install_dependencies rsync

    echo "🌐 Preparing $host_addr $progress..."

    ssh_open_master "$host_addr" || { echo "❌ Error: failed to connect with $host_addr"; return 1; }

    # rsync must exist on both ends of the copy, so check the target before using it
    # (jq is installed by the target's own installer at the start of main)
    if ! ssh "${SSH_OPTS[@]}" "$host_addr" 'command -v rsync >/dev/null'; then
        echo "❌ Error: rsync missing on $host_addr - install it there first (e.g. sudo apt install rsync)"
        return 1
    fi

    if $CLEAN_BUILD; then
        # -t: sudo on the host asks for the password itself, if it needs one
        # ssh's own messages gray. the host counts the removed files on one line, like rsync's progress
        local clean
        clean=$(printf %q 'total=$(sudo find "$0" -mindepth 1 2>/dev/null | wc -l); sudo rm -rfv "$0"/* | awk -v t="$total" '\''{ if (++n % 500 == 0) { printf "\r  removing %d of %d files", n, t; fflush() } } END { printf "\r  removed %d files                    \n", n }'\''')
        ssh "${SSH_OPTS[@]}" -t "$host_addr" "bash -c $clean $REMOTE_DIR" 2> >(ui_dim_lines >&2)
    fi

    rsync -az --checksum --info=progress2 --no-inc-recursive -e "ssh ${SSH_OPTS[*]}" --exclude='.git' --exclude='logs' --exclude='.venv' ./ "$host_addr:$REMOTE_DIR/" || {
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
    ssh "${SSH_OPTS[@]}" -q $tty "$host_addr" "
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

# check_smb_conflicts - before anything is synced or deployed: the hub's smb port must not be held by something other
# than rueckgrat_smb, unless the setup already asked and "continue anyway" was chosen. with -y it stops
# Usage: check_smb_conflicts
check_smb_conflicts() {
    local addr port holder
    while IFS=$'\t' read -r addr port; do
        [[ -z "${SMB_CONFLICT_OK[$addr:$port]:-}" ]] || continue
        holder=$(smb_conflict "$addr" "$port") || continue
        print_section
        smb_conflict_message "$addr" "$port" "$holder"
        if [[ "$YES" == true ]]; then
            echo "     ❌ Error: stopping, -y does not continue with an SMB port that is in use"
            exit 1
        fi
        read_tty "     Continue with smb on port $port anyway? (y/N): " "N"
        [[ "$REPLY" =~ ^[Yy] ]] || { echo "     ❌ Error: installation stopped, free SMB port $port on $addr and start again"; exit 0; }
    done < <(jq -r --arg none "$HUB_FILE_SHARE_DEFAULT" --arg port "$HUB_SMB_PORT_DEFAULT" \
        '.hosts[] | select(.hub != null and (.hub.file_share.kind // $none) == "smb") | "\(.addr)\t\(.hub.file_share.port // $port)"' "$CONFIG_FILE")
}

# deploy_on_hosts - install all hosts of the config at the same time
# First the copies, one after the other (an --in-place install writes into the folder they are made from),
# then every host installs in the background into logs/install-<host>.log. Hosts don't need each other
# during the install, the hub and the nodes only get each other's addresses from the config.
# Usage: deploy_on_hosts
deploy_on_hosts() {
    print_section
    echo "📦 Deploy"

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
    info_line "   cloudflare   $cf_addr -> hub $hub_addr:$hub_port"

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
    echo "  --fresh | -f                        Perform clean build/install (remove previous)"
    echo "  --verbose | -v                      Enable verbose output"
    echo "  --yes | -y                          Non interactive where possible"
    echo "  --no-scan                           Don't search the LAN for target hosts, only type them in"
    echo "  --plain                             Plain questions instead of the gum screens"
    echo "  --apk | -a                          Only build the Android APK of the chat client, then exit"
    echo "  --linux-packages | -l  [APP]        Only build the Linux packages of the chat (default) or surveillance client"
    echo "                                      (deb, rpm, Arch, tar.gz, AppImage), then exit"
    echo "  --user | -u            USER         Sudo username"
    echo "  --info | -i                         Print system info"
    echo "  --help | -h                         Show this help"
    echo ""
    echo "Caddy:"
    echo "  --caddy_key            FILE         Path to caddy private key file"
    echo "  --caddy_cert           FILE         Path to caddy certificate file"
    echo ""
    echo "Expert:"
    echo "  --sync | -s                         Dev mode: rsync local tree to remote hosts only"
    echo "  --in-place                          Install in the current directory when the target is this host"
    echo "  --host-config | -hc    STRING       partial config for just one host"    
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
    print_section
    echo "🔐 Get sudo"
    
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
    # sudo's own warnings (e.g. "unable to resolve host") gray, as a step under a heading
    err=$(sudo -n test -f "$f" 2>&1) && left=true || left=false
    [ -z "$err" ] || printf '%s\n' "$err" | sed 's/^/    \x1b[38;5;245m/; s/$/\x1b[0m/'
    $left || exit 3
    echo "  $(uname -n): $f is left over from an earlier run, it gets removed at the end"
    exit 0
fi
echo "\n  $(uname -n): sudo password for $(id -un), asked only once for the whole install"
sudo -p '  [sudo] password for %u: ' sh -c '
    t=$(mktemp "$1/.rueckgrat-install.XXXXXX") || exit 1
    printf "# added by the Rueckgrat installer on %s, removed again when the install ends\n%s ALL=(ALL) NOPASSWD: ALL\n" "$(date "+%F %T")" "$2" > "$t" &&
        chmod 0440 "$t" && visudo -cf "$t" >/dev/null && mv "$t" "$1/rueckgrat-install" || { rm -f "$t"; exit 1; }
' sh /etc/sudoers.d "$(id -un)" || exit 1
sudo -n true 2>/dev/null || echo "  ⚠️ Warning: $(uname -n): sudo still asks for a password, another sudoers rule wins over $f"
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
        ssh "${SSH_OPTS[@]}" -t "$host" "$SUDO_PREPARE_CMD" 2> >(ui_dim_lines >&2) || rc=$?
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
    echo "Copying files to $host_addr..."
    
    ssh_open_master "$host_addr" || { echo "❌ Error: failed to connect with $host_addr"; return 1; }
    
    rsync -az --checksum --info=progress2 --no-inc-recursive -e "ssh ${SSH_OPTS[*]}" \
        --exclude='.git' --exclude='logs' --exclude='build/' \
        ./ "$host_addr:$remote_dir/" || {
        echo "❌ Error: rsync failed for $host_addr"
        return 1
    }
    echo "✅ Synced to $host_addr:~/$remote_dir/"
}

sync_on_hosts() {
    print_section
    echo "🔄 Sync to hosts"

    install_dependencies rsync jq

    while IFS= read -r host_config; do    
        host_addr=$(echo "$host_config" | jq -r '.addr')        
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
readonly HUB_MEILISEARCH_PORT_DEFAULT=8600        # Meilisearch next to NOMAD (NOMAD Supply Depot), on the NOMAD host
readonly HUB_SMB_PORT_DEFAULT=445                  # the smb service's port on the hub's machine (in its container always 445)
readonly LLAMA_SERVER_MODEL_DEFAULT="cognitivecomputations_Dolphin-Mistral-24B-Venice-Edition-Q6_K_L"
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

# what the answers may look like (plain prompts and gum forms)
readonly PORT_PATTERN='^([1-9][0-9]{0,3}|[1-5][0-9]{4}|6[0-4][0-9]{3}|65[0-4][0-9]{2}|655[0-2][0-9]|6553[0-5])$'
readonly HHMM_PATTERN='^([01][0-9]|2[0-3]):[0-5][0-9]$'
readonly NUMBER_PATTERN='^[0-9]+$'
readonly POSITIVE_PATTERN='^[1-9][0-9]*$'
readonly NAMES_PATTERN='^ *[A-Za-z0-9._~+-]+( *, *[A-Za-z0-9._~+-]+)* *,? *$'     # .env and sed safe, no paths
readonly IP_PATTERN='^([0-9]{1,3}\.){3}[0-9]{1,3}$'
readonly HOST_NAME_PATTERN='^[A-Za-z0-9._-]+$'
readonly SECRET_KEY_PATTERN='^[A-Za-z0-9._~+/=-]{32,}$'     # .env and sed safe, long enough to not be guessable
readonly HF_TOKEN_PATTERN='^[A-Za-z0-9_-]+$'
readonly TOKEN_PATTERN='^[^ ]+$'
readonly URL_PATTERN='^[^ ]*$'
readonly PATH_PATTERN='^/[^ ]*$'

main() {   
    export DOCKER_BUILDKIT=1
    export COMPOSE_DOCKER_CLI_BUILD=1

    get_info    # the GPU is detected later, after pciutils may have been installed
    
    CONFIG_FILE=""
    CONFIG_ARG=""      # the config given with -c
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
    PLAIN=false
    GUM=""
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
                CONFIG_ARG="$2"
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
            --caddy_key)
                if [[ -z "${2:-}" ]]; then
                    echo "❌ Error: --caddy_key requires a filename"
                    exit 1
                fi
                KEY_FILE="$2"
                shift 2
                ;;
            --caddy_cert)
                if [[ -z "${2:-}" ]]; then
                    echo "❌ Error: --caddy_cert requires a filename"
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
            --plain) PLAIN=true; shift ;;
            -a|--apk) APK_ONLY=true; shift ;;
            -l|--linux-packages)
                LINUX_PACKAGES_ONLY=true
                if [[ "${2:-}" == chat || "${2:-}" == surveillance ]]; then LINUX_PACKAGES_APP="$2"; shift; fi
                shift
                ;;
            -y|--yes) YES=true; shift ;;
            -h|--help) usage; exit 0 ;;
            -i|--info) detect_gpu_backend; info; exit 0 ;;
            *) echo "Unknown option: $1"; exit 1 ;;
        esac
    done

    # what the installer itself needs from the start: jq, curl (gum), pciutils (GPU detection) and gnupg (NVIDIA toolkit).
    # --apk and --linux-packages only build, they check their own packages
    if ! $APK_ONLY && ! $LINUX_PACKAGES_ONLY; then
        deps_missing=false
        for pkg in jq curl pciutils gnupg; do
            eval "${pkg_check[$pkg]:-command -v $pkg &> /dev/null}" || deps_missing=true
        done
        if $deps_missing; then
            get_sudo_user
            install_dependencies jq curl pciutils gnupg
        fi
    fi
    detect_gpu_backend

    ui_init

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

        setup
        confirm_install_configuration

        gen_caddy_cert

        # every sudo password prompt now, then the install runs without you
        sudo_prepare_hosts $(jq -r '.hosts[].addr, (if .cloudflare.enabled == true then .cloudflare.addr // empty else empty end)' "$CONFIG_FILE")

        check_smb_conflicts

        local hosts_failed=false
        deploy_on_hosts || hosts_failed=true

        deploy_cloudflare_node

        build_chat_apk || true

        if $hosts_failed; then
            echo "❌ Error: not every host was installed, see above"
            exit 1
        fi

        if [[ -n "$GUM" ]]; then
            ui_banner "All done! Enjoy Rückgrat ✨" "" "live logs of all services: cd rueckgrat && docker compose logs -f"
        else
            echo "All done! Enjoy Rueckgrat ✨"
            echo "follow live logs of all services in this compose project: cd rueckgrat && docker compose logs -f"
            print_section
        fi
    fi
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
    main "$@"
fi