#!/bin/sh
# Runs romArr as PUID:PGID (linuxserver.io style) so files it writes aren't owned by root.
set -eu

umask "${UMASK:-022}"

if [ "$(id -u)" = "0" ]; then
    mkdir -p /config
    chown -R "${PUID}:${PGID}" /config
    exec setpriv --reuid="${PUID}" --regid="${PGID}" --clear-groups "$@"
fi

exec "$@"
