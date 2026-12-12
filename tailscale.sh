#!/bin/bash
# TV Messenger remote-access setup: Tailscale, the private
# network that makes the no-login admin page reachable from your
# own devices anywhere, with no ports opened on the viewer's
# router. Run as the device user (not root):  bash tailscale.sh
# It uses sudo where Tailscale needs it. Re-running is safe: an
# installed package and a completed enrollment are both left
# exactly as they are, and the script just reports the address.
#
# What it does:
#   1. Installs Tailscale with the official installer (skipped
#      if the package is already installed).
#   2. Enrolls the box with `tailscale up` (skipped if already
#      enrolled). This step is deliberately interactive: it
#      prints a sign-in link, and YOU open it and approve the
#      machine in your own Tailscale account. That click ties
#      the box to your account, so no script can - or should -
#      do it for you. The script waits while you do it.
#   3. Prints the box's tailnet address and the admin page URL
#      to test with.
# install.sh does NOT run this script: enrollment is a
# deliberate act to do on-site, not part of the automatic
# install. See HOWTO.md section 12 for the manual steps and
# the security notes.
set -e
cd "$(dirname "$0")"

echo "== tailscale package =="
if command -v tailscale >/dev/null 2>&1; then
  echo "tailscale already installed ($(tailscale version | head -1))"
else
  curl -fsSL https://tailscale.com/install.sh | sh
  if ! command -v tailscale >/dev/null 2>&1; then
    echo "ERROR: the installer finished but tailscale is still not"
    echo "on the PATH. Run the two commands in HOWTO.md section 12"
    echo "by hand to see the installer's own error."
    exit 1
  fi
fi

echo "== enrollment =="
if tailscale ip -4 >/dev/null 2>&1; then
  echo "already enrolled - skipping tailscale up"
else
  echo "Starting enrollment. A sign-in link appears below: open it"
  echo "on your phone or computer, sign in to YOUR Tailscale"
  echo "account, and approve this machine. This script waits."
  sudo tailscale up
fi

IP="$(tailscale ip -4)"
echo
echo "Done. This box's tailnet address: $IP"
echo "Verify from your phone with Wi-Fi OFF (cellular only, truly"
echo "remote):  http://$IP:8080/admin"
echo "SSH works the same way:  ssh $(whoami)@$IP"
echo "Keep your Tailscale account login strong (passkey or"
echo "two-factor) - it is now the lock on the admin page's door."
