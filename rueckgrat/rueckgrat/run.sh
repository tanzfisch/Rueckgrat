#!/bin/bash

cd "$(dirname "$0")"
if [[ -f ".venv/bin/activate" ]]; then
    source .venv/bin/activate
    PYTHON=".venv/bin/python"
elif [[ -f "../surveillance/.venv/bin/python" ]]; then
    PYTHON="../surveillance/.venv/bin/python"
else
    PYTHON="python3"
fi
mkdir -p ../../logs

FLET_DESKTOP_FLAVOR=full "$PYTHON" -m app.main --logfile ../../logs/rueckgrat.log "$@"
