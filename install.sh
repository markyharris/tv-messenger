#!/bin/bash
# TV Messenger installer for Raspberry Pi OS Lite (Bookworm).
# Run as the device user (not root):  bash install.sh
# It installs packages, builds a venv, and registers two systemd
# USER services (message service + kiosk). Re-running is safe.
set -e
cd "$(dirname "$0")"
ME="$(whoami)"

echo "== packages =="
sudo apt update
sudo apt install -y cec-utils cage chromium python3-venv

echo "== python venv =="
python3 -m venv .venv
.venv/bin/pip install --quiet flask

echo "== config =="
if [ ! -f config.json ]; then
  cp config.json.example config.json
  echo "Created config.json from the example - EDIT IT (ntfy topic,"
  echo "physical addresses) before relying on the service."
fi

echo "== systemd user services =="
mkdir -p ~/.config/systemd/user

cat > ~/.config/systemd/user/tvmsg.service <<EOF
[Unit]
Description=TV Messenger message service
After=network-online.target

[Service]
WorkingDirectory=$HOME/tv-messenger
ExecStart=$HOME/tv-messenger/.venv/bin/python $HOME/tv-messenger/tvmsg.py
Restart=always
RestartSec=5

[Install]
WantedBy=default.target
EOF

cat > ~/.config/systemd/user/tvmsg-kiosk.service <<EOF
[Unit]
Description=TV Messenger kiosk display
After=tvmsg.service network-online.target

[Service]
ExecStart=/usr/bin/cage -- chromium --kiosk --noerrdialogs --disable-infobars --check-for-update-interval=31536000 --autoplay-policy=no-user-gesture-required http://127.0.0.1:8080/
Restart=always
RestartSec=5

[Install]
WantedBy=default.target
EOF

loginctl enable-linger "$ME" || true
systemctl --user daemon-reload
systemctl --user enable --now tvmsg.service
systemctl --user enable --now tvmsg-kiosk.service

echo
echo "Done. Service status:"
systemctl --user --no-pager status tvmsg.service | head -5 || true
echo
echo "Test from this Pi:   curl -X POST localhost:8080/message -H 'Content-Type: application/json' -d '{\"text\":\"Test message\",\"sender\":\"Mark\"}'"
echo "Admin (later phase): http://tvmsg.local:8080/admin"
echo "NOTE: this script assumes the repo lives at ~/tv-messenger."
echo "Comitup (rehoming) is installed as a separate step - see SPEC.md."
