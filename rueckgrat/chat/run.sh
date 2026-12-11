#!/bin/bash

source .venv/bin/activate

# #273 the full desktop client: the cameras tool's video player (flet-video, mpv)
FLET_DESKTOP_FLAVOR=full .venv/bin/python -m app.main --logfile ../../logs/chat.log