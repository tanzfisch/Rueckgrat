#!/bin/bash

cd "$(dirname "$0")" || exit 1

# The .venv is set up here, the way the removed install.sh did it: create it if missing and install the requirements
# (which bring the shared client_common as -e ../client_common). A stamp inside .venv remembers what was installed,
# so the requirements are only installed again when requirements_desktop.txt or client_common/pyproject.toml changed.
requirements=requirements_desktop.txt
stamp=.venv/.requirements.sha256

create_venv() {
    rm -rf .venv
    python3 -m venv .venv 2>/dev/null && return 0
    # Debian/Ubuntu without the python3-venv package has no ensurepip: make the venv without pip and fetch pip
    rm -rf .venv
    python3 -m venv --without-pip .venv || return 1
    local get_pip
    get_pip=$(mktemp) || return 1
    if curl -fsSL https://bootstrap.pypa.io/get-pip.py -o "$get_pip" && .venv/bin/python "$get_pip" --quiet; then
        rm -f "$get_pip"
        return 0
    fi
    rm -f "$get_pip"
    return 1
}

# a venv without pip (e.g. left by a failed earlier attempt) is made again
if ! .venv/bin/python -m pip --version >/dev/null 2>&1; then
    create_venv || { rm -rf .venv; echo "Error: could not create .venv with pip (install the python3-venv package, e.g. sudo apt install python3-venv)" >&2; exit 1; }
fi
wanted=$(cat "$requirements" ../client_common/pyproject.toml | sha256sum | cut -d' ' -f1)
if [ "$(cat "$stamp" 2>/dev/null)" != "$wanted" ]; then
    echo "Installing $requirements into .venv..."
    .venv/bin/python -m pip install -r "$requirements" || { echo "Error: could not install $requirements" >&2; exit 1; }
    echo "$wanted" > "$stamp"
fi

source .venv/bin/activate
mkdir -p ../../logs

# #273 the full desktop client: the cameras tool's video player (flet-video, mpv)
FLET_DESKTOP_FLAVOR=full .venv/bin/python -m app.main --logfile ../../logs/chat.log "$@"
