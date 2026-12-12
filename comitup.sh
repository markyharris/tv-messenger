#!/bin/bash
# TV Messenger rehoming setup: Comitup, the captive-portal Wi-Fi
# join that lets the box move to a new home or network with no
# keyboard, monitor, or SSH session. Run as the device user
# (not root):  bash comitup.sh [HotspotName]
# It uses sudo for the system-level parts. Re-running is safe:
# an installed package, a name already set, and a running
# service are all left exactly as they are.
#
# What it does:
#   1. Installs Comitup from the Debian repo (skipped if the
#      package is already installed).
#   2. Names the setup hotspot in /etc/comitup.conf - the
#      argument if given, else TVMsg-Setup - but only if no
#      name is set yet, so a name you chose by hand is never
#      overridden.
#   3. Enables the comitup service, restarting it if the name
#      just changed.
# Behavior afterwards is automatic: if the box boots onto a
# known network, Comitup checks and stands down; if it cannot
# connect, after a few minutes it broadcasts the hotspot and
# serves the setup page at http://10.41.0.1. install.sh runs
# this script at the end of a fresh install. See HOWTO.md
# section 15 for the one-time rehearsal and the field notes.
set -e
cd "$(dirname "$0")"

AP_NAME="${1:-TVMsg-Setup}"
CONF=/etc/comitup.conf

echo "== comitup package =="
if dpkg -s comitup >/dev/null 2>&1; then
  echo "comitup already installed (version $(dpkg-query -W -f='${Version}' comitup))"
else
  sudo apt update
  sudo apt install -y comitup
fi

echo "== hotspot name =="
CHANGED=""
if grep -q '^ap_name' "$CONF"; then
  echo "hotspot name already set: $(grep '^ap_name' "$CONF" | head -1 | sed 's/^ap_name:[[:space:]]*//')"
else
  echo "ap_name: $AP_NAME" | sudo tee -a "$CONF" >/dev/null
  echo "hotspot name set to $AP_NAME"
  CHANGED=1
fi

echo "== service =="
sudo systemctl enable comitup >/dev/null
if [ -n "$CHANGED" ]; then
  sudo systemctl restart comitup
  echo "service enabled; restarted to pick up the name"
else
  sudo systemctl start comitup
  echo "service enabled and running"
fi

echo
echo "Done. Verify with:"
echo "  systemctl is-enabled comitup   (expect: enabled)"
echo "  systemctl is-active comitup    (expect: active)"
echo "Reboot once and confirm the box rejoins your Wi-Fi as usual,"
echo "then rehearse the hotspot once - HOWTO.md section 15 walks it."
