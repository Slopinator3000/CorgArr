#!/bin/sh
# Starts the headless Suwayomi server (optional) and CorgArr, and stops both together.
set -e

SW=""
if [ "${CORGARR_EMBEDDED_SUWAYOMI:-true}" = "true" ]; then
    # Keep Suwayomi's data (extensions, database, downloads) in the /config volume.
    DATA=/home/suwayomi/.local/share/Tachidesk
    mkdir -p /config/suwayomi
    if [ ! -L "$DATA" ]; then
        rm -rf "$DATA"
        ln -s /config/suwayomi "$DATA"
    fi
    BIND_IP=127.0.0.1 WEB_UI_ENABLED=false DOWNLOAD_AS_CBZ=true /home/suwayomi/startup_script.sh &
    SW=$!
fi

/opt/venv/bin/uvicorn corgarr.main:app --host 0.0.0.0 --port 8787 &
APP=$!

stop() {
    kill -TERM "$APP" $SW 2>/dev/null || true
}
trap stop TERM INT

wait "$APP" || true
stop
wait
