#!/bin/bash
# ===============================================
# Build the Rückgrat chat and surveillance clients: the Android APK of the chat and the Linux packages
# of chat or surveillance (deb, rpm, Arch, tar.gz, AppImage), in dist/. Was the --apk / --linux-packages part of install.sh
# ===============================================

set -euo pipefail

trap 'echo "❌ Error: Error on line $LINENO"' ERR

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORKING_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
YES=false

print_section() {
    printf '\033[36m%*s\033[0m\n' "$(tput cols 2>/dev/null || echo 80)" '' | tr ' ' '_'
    echo ""
}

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

# as_root - run a command as root: directly when this script runs as root (e.g. the release container), else with sudo
# Usage: as_root CMD [ARG ...]
as_root() {
    if [[ "$(id -u)" -eq 0 ]]; then "$@"; else sudo "$@"; fi
}

# install_pkg - Install packages using distro-specific package manager
# Usage: install_pkg pkg1 [pkg2 ...]
# Args:
#   $@ - Package names to install
install_pkg() {
    case "$DISTRO" in
        *debian*|*ubuntu*) as_root apt-get update -y && as_root apt-get install -y "$@" ;;
        *fedora*|*rhel*|*centos*|*rocky*|*alma*) as_root dnf install -y "$@" ;;
        *arch*) as_root pacman -Syu --noconfirm "$@" ;;
        *suse*|*opensuse*) as_root zypper install -y "$@" ;;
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
    local pkg check  # not the caller's pkg: bash locals are visible to the functions they call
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

detect_distro() {
    if [[ -f /etc/os-release ]]; then
        . /etc/os-release
        DISTRO=${ID_LIKE:-$ID}
    else
        echo "❌ Error: failed to detect distro"
        exit 1
    fi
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
        echo "   The hub setup generates it. Without it the app will not trust the hub."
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
# Returns: 1 if the build failed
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

    # never ship a package named after something else (a .deb named pkg-config replaces the system's pkg-config)
    if [[ "$pkg" != "rueckgrat-$app" ]]; then
        echo "❌ Error: the package name is '$pkg', expected 'rueckgrat-$app'"
        return 1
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
            if [[ $ext == deb ]] && command -v dpkg-deb &> /dev/null && [[ "$(dpkg-deb -f "$file" Package)" != "$pkg" ]]; then
                echo "❌ Error: $file is the package '$(dpkg-deb -f "$file" Package)', expected '$pkg', removed"
                rm -f "$file"
                ok=false
                continue
            fi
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

# usage - Display help message
# Usage: usage
usage() {
    echo "Usage: $0 [OPTIONS]"
    echo "Options:"
    echo "  --apk | -a                          Build the Android APK of the chat client"
    echo "  --linux-packages | -l  [APP]        Build the Linux packages of the chat (default) or surveillance client"
    echo "                                      (deb, rpm, Arch, tar.gz, AppImage)"
    echo "  --yes | -y                          Non interactive where possible"
    echo "  --help | -h                         Show this help"
    echo ""
    echo "Output: dist/ in the repository root"
}

main() {
    local apk=false linux_packages=false app=chat
    while [[ $# -gt 0 ]]; do
        case $1 in
            -a|--apk) apk=true; shift ;;
            -l|--linux-packages)
                linux_packages=true
                if [[ "${2:-}" == chat || "${2:-}" == surveillance ]]; then app="$2"; shift; fi
                shift
                ;;
            -y|--yes) YES=true; shift ;;
            -h|--help) usage; exit 0 ;;
            *) echo "Unknown option: $1"; usage; exit 1 ;;
        esac
    done
    if ! $apk && ! $linux_packages; then
        usage
        exit 1
    fi

    detect_distro

    if $linux_packages; then
        echo "🐧 Rückgrat ${app^} Linux Packages"
        [[ -d "$WORKING_DIR/rueckgrat/$app" ]] || { echo "❌ Error: no rueckgrat/$app in $WORKING_DIR"; exit 1; }
        build_linux_packages "$app" || exit 1
        print_section
    fi
    if $apk; then
        echo "📱 Rückgrat Chat APK"
        [[ -d "$WORKING_DIR/rueckgrat/chat" ]] || { echo "❌ Error: no rueckgrat/chat in $WORKING_DIR"; exit 1; }
        build_chat_apk true || exit 1
        print_section
    fi
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
    main "$@"
fi
