#!/bin/bash

cd "$(dirname "$0")"
source .venv/bin/activate
mkdir -p ../../logs

FLET_DESKTOP_FLAVOR=full .venv/bin/python -m app.main --logfile ../../logs/surveillance.log
