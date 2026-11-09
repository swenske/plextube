#!/bin/sh
# When the container starts as root (no "user:" in the compose file), make the bind mounts usable by
# the application user (PUID:PGID, default 1000:1000) and drop privileges. Started with "user:", it
# just runs the command.
set -e
if [ "$(id -u)" = "0" ]; then
  PUID=${PUID:-1000}
  PGID=${PGID:-1000}
  chown "$PUID:$PGID" /data /media /media/.incoming ${PLEXTUBE_INCOMING_DIR:+"$PLEXTUBE_INCOMING_DIR"} 2>/dev/null || true
  chown -R "$PUID:$PGID" /data 2>/dev/null || true
  exec gosu "$PUID:$PGID" "$@"
fi
exec "$@"
