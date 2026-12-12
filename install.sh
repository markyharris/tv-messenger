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
# Empty topics fail SILENTLY: an empty ntfy_topic runs the
# service with ntfy disabled (a box that never shows a message),
# and an empty ack_topic makes the button's "I saw it" report a
# no-op. So any topic still empty gets a random one generated
# here and printed once: the topics are the password to the TV,
# born on this box and never stored in the repo. A topic that
# is already set is left alone and never printed.
TOPICS="$(python3 - <<'PYEOF'
import json, secrets
try:
    cfg = json.load(open("config.json"))
except Exception:
    print("ERROR")
    print("ERROR")
    raise SystemExit
changed = False
if (cfg.get("ntfy_topic") or "").strip():
    print("SET")
else:
    t = "tvmsg-" + secrets.token_hex(10)
    cfg["ntfy_topic"] = t
    changed = True
    print(t)
if (cfg.get("ack_topic") or "").strip():
    print("SET")
else:
    t = "tvmsg-mom-" + secrets.token_hex(10)
    cfg["ack_topic"] = t
    changed = True
    print(t)
if changed:
    json.dump(cfg, open("config.json", "w"), indent=2, sort_keys=True)
PYEOF
)"
NTFY_LINE="$(printf '%s\n' "$TOPICS" | sed -n '1p')"
ACK_LINE="$(printf '%s\n' "$TOPICS" | sed -n '2p')"
if [ "$NTFY_LINE" = "ERROR" ]; then
  echo "WARNING: could not read config.json - set the ntfy topics"
  echo "by hand in the admin page before relying on the service."
elif [ "$NTFY_LINE" = "SET" ] && [ "$ACK_LINE" = "SET" ]; then
  echo "ntfy topics already set in config.json - leaving them."
else
  echo
  if [ "$NTFY_LINE" != "SET" ]; then
    echo "  *** Message topic (senders post to this one):"
    echo "  ***   $NTFY_LINE"
  fi
  if [ "$ACK_LINE" != "SET" ]; then
    echo "  *** Ack topic (family subscribes for button reports):"
    echo "  ***   $ACK_LINE"
  fi
  echo "  *** Write down any topic printed above and keep them"
  echo "  *** somewhere safe. The message topic is the password"
  echo "  *** to this TV. Both are saved in config.json and"
  echo "  *** shown in the admin page too."
  echo
fi
echo "Still to set before relying on the service: the HDMI physical"
echo "addresses for your TV (admin page, TV Setup section)."

echo "== wifi power saving =="
# Pi Wi-Fi power saving causes latency stalls, timeouts, and a
# box that is hard to reach - turn it off on every saved Wi-Fi
# profile (802-11-wireless.powersave 2 = disable). Takes effect
# the next time each connection comes up. A box on Ethernet has
# no Wi-Fi profiles and skips this. Profiles created later (a
# Comitup portal join at a new house) start with power saving
# on again - HOWTO.md section 15 has the one command for them.
if command -v nmcli >/dev/null 2>&1; then
  nmcli -t -f NAME,TYPE connection show | while IFS=: read -r cname ctype; do
    if [ "$ctype" = "802-11-wireless" ]; then
      if sudo nmcli connection modify "$cname" 802-11-wireless.powersave 2; then
        echo "power saving off: $cname"
      else
        echo "WARNING: could not update profile: $cname"
      fi
    fi
  done
else
  echo "NetworkManager not found - if this box uses Wi-Fi, set"
  echo "power saving off by hand (HOWTO.md section 13)."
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
