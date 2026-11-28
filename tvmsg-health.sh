#!/bin/bash
# TV Messenger health check: restart the message service after 3
# consecutive failed health probes - but never while a message is
# on screen. Run by tvmsg-health.timer every 2 minutes; installed
# by resilience.sh. Safe to run by hand any time.
PORT="${TVMSG_HEALTH_PORT:-8080}"
BASE="http://127.0.0.1:$PORT"
STATE="$HOME/.tvmsg-health-fails"

if curl -fsS -m 5 "$BASE/health" >/dev/null 2>&1; then
  echo 0 > "$STATE"
  exit 0
fi

fails=0
if [ -f "$STATE" ]; then
  fails="$(cat "$STATE" 2>/dev/null || echo 0)"
fi
case "$fails" in ''|*[!0-9]*) fails=0 ;; esac
fails=$((fails + 1))
echo "$fails" > "$STATE"
[ "$fails" -lt 3 ] && exit 0

# The service is not answering health probes. If it is somehow up
# and showing a message, leave it alone until the next round.
if curl -fsS -m 5 "$BASE/state" 2>/dev/null | grep -q '"showing": *true'; then
  exit 0
fi

logger -t tvmsg-health \
  "restarting tvmsg after $fails failed health checks" || true
systemctl --user restart tvmsg.service
echo 0 > "$STATE"
