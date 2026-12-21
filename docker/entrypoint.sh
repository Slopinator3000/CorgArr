#!/bin/sh
# Starts the headless Suwayomi server (optional) and CorgArr, and stops both together.
set -e

# Started as root: make /config writable for the app user, then drop to it.
# PUID and PGID choose that user (default 1000:1000), as in linuxserver images.
if [ "$(id -u)" = "0" ]; then
    PUID="${PUID:-1000}"
    PGID="${PGID:-1000}"
    mkdir -p /config
    if [ "$(stat -c %u:%g /config)" != "$PUID:$PGID" ]; then
        chown -R "$PUID:$PGID" /config
    fi
    export HOME=/home/suwayomi
    if ! setpriv --reuid="$PUID" --regid="$PGID" --clear-groups test -w /library; then
        echo "WARNING: /library is not writable by $PUID:$PGID. Imports will fail until it is." >&2
    fi
    exec setpriv --reuid="$PUID" --regid="$PGID" --clear-groups "$0" "$@"
fi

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
