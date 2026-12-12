#!/bin/bash
# TV Messenger installer for Raspberry Pi OS Lite (Bookworm/Trixie).
# Run as the device user (not root):  bash install.sh
# It installs packages, builds a venv, and registers two systemd
# USER services (message service + kiosk). Re-running is safe.
set -e
cd "$(dirname "$0")"
ME="$(whoami)"

echo "== packages =="
sudo apt update
sudo apt install -y cec-utils cage chromium python3-venv seatd alsa-utils fonts-noto-color-emoji

echo "== seatd (cage needs a seat; without it the kiosk crash-loops) =="
sudo systemctl enable --now seatd
# The seatd socket group is 'seat' on some distros, '_seatd' on Debian
# Trixie. Add the user to whichever exists; never abort the install
# over this (an earlier version of this script died here via set -e).
for g in seat _seatd; do
  if getent group "$g" >/dev/null; then
    sudo usermod -aG "$g" "$ME" || true
    echo "Added $ME to group $g (takes effect after a reboot)."
  fi
done
echo "NOTE: if this is the first install, REBOOT once after this script"
echo "so the seat group membership takes effect for the kiosk service."

echo "== audio: default output to the HDMI card, not the headphone jack =="
HDMI_CARD="$(aplay -l 2>/dev/null | grep -i vc4 | head -1 | sed -E 's/^card ([0-9]+).*/\1/')"
if [ -n "$HDMI_CARD" ]; then
  printf 'defaults.pcm.card %s\ndefaults.ctl.card %s\n' "$HDMI_CARD" "$HDMI_CARD" > ~/.asoundrc
  echo "ALSA default set to HDMI card $HDMI_CARD (~/.asoundrc)."
else
  echo "No vc4 HDMI card found in aplay -l; set ~/.asoundrc manually."
fi

echo "== python venv =="
python3 -m venv .venv
.venv/bin/pip install --quiet flask

echo "== config =="
if [ ! -f config.json ]; then
  cp config.json.example config.json
  echo "Created config.json from the example."
fi
# A config with an empty ntfy_topic runs with ntfy DISABLED - a
# silent box that never shows a message. If the topic is empty,
# generate the random one here and print it once: the topic is
# the password to the TV, so it is born on this box and never
# lives in the repo. An existing topic is left alone and is
# never printed.
TOPIC="$(python3 - <<'PYEOF'
import json, secrets
try:
    cfg = json.load(open("config.json"))
except Exception:
    print("ERROR")
    raise SystemExit
if (cfg.get("ntfy_topic") or "").strip():
    print("SET")
else:
    topic = "tvmsg-" + secrets.token_hex(10)
    cfg["ntfy_topic"] = topic
    json.dump(cfg, open("config.json", "w"), indent=2, sort_keys=True)
    print(topic)
PYEOF
)"
if [ "$TOPIC" = "SET" ]; then
  echo "ntfy topic already set in config.json - leaving it as is."
elif [ "$TOPIC" = "ERROR" ]; then
  echo "WARNING: could not read config.json - set the ntfy topic"
  echo "by hand in the admin page before relying on the service."
else
  echo
  echo "  *** Your ntfy topic: $TOPIC"
  echo "  *** Write it down. Senders subscribe to it in the ntfy"
  echo "  *** app, and it is the password to this TV. It is saved"
  echo "  *** in config.json and shown in the admin page too."
  echo
fi
echo "Still to set before relying on the service: the HDMI physical"
echo "addresses for your TV (admin page, TV Setup section)."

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

# NOTE: no --alsa-output-device flag for Chromium. The bench proved
# it kills the chime outright (v0.1.3 was silent with it, while the
# faint-but-audible v0.1.2 run used plain .asoundrc routing). Audio
# follows the ALSA default set above (~/.asoundrc -> HDMI card).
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

cat > ~/.config/systemd/user/tvmsg-update.service <<EOF
[Unit]
Description=TV Messenger updater (git pull + restart, on demand)
After=network-online.target

[Service]
Type=oneshot
ExecStart=-/usr/bin/git -C $HOME/tv-messenger pull --ff-only
ExecStart=/usr/bin/systemctl --user restart tvmsg.service tvmsg-kiosk.service
EOF

echo "== reboot + shutdown permission for the admin page =="
echo "$ME ALL=(root) NOPASSWD: /usr/bin/systemctl reboot, /usr/bin/systemctl poweroff" | sudo tee /etc/sudoers.d/tvmsg >/dev/null
sudo chmod 440 /etc/sudoers.d/tvmsg

loginctl enable-linger "$ME" || true
systemctl --user daemon-reload
systemctl --user enable --now tvmsg.service
systemctl --user enable --now tvmsg-kiosk.service
systemctl --user restart tvmsg.service tvmsg-kiosk.service || true

echo "== resilience (watchdog, health timer, fsck auto-repair) =="
bash resilience.sh || echo "resilience.sh hit a problem - rerun it manually: bash resilience.sh"

echo "== rehoming (Comitup setup hotspot, for a future move) =="
bash comitup.sh || echo "comitup.sh hit a problem - rerun it manually: bash comitup.sh"

echo
echo "Done. Service status:"
systemctl --user --no-pager status tvmsg.service | head -5 || true
echo
echo "Test from this Pi:   curl -X POST localhost:8080/message -H 'Content-Type: application/json' -d '{\"text\":\"Test message\",\"sender\":\"Mark\"}'"
echo "Admin: http://tvmsg.local:8080/admin"
echo "NOTE: this script assumes the repo lives at ~/tv-messenger."
echo "Remote access (optional): run  bash tailscale.sh  to enroll this"
echo "box in your Tailscale network. It needs your account sign-in,"
echo "so it is a deliberate step, not part of the automatic install."
