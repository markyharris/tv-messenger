#!/bin/bash
# TV Messenger resilience setup: the self-healing layers for an
# unattended Pi. Run as the device user (not root): bash resilience.sh
# It uses sudo for the system-level parts. Re-running is safe.
# A reboot is needed afterwards for the watchdog and the fsck boot
# flag to take effect.
set -e
cd "$(dirname "$0")"
ME="$(whoami)"

echo "== 1. hardware watchdog (hangs and panics reboot the Pi) =="
# Enable the SoC watchdog device.
BOOTCFG=""
for f in /boot/firmware/config.txt /boot/config.txt; do
  if [ -f "$f" ]; then BOOTCFG="$f"; break; fi
done
if [ -n "$BOOTCFG" ]; then
  if grep -q '^dtparam=watchdog=on' "$BOOTCFG"; then
    echo "watchdog already enabled in $BOOTCFG"
  else
    echo 'dtparam=watchdog=on' | sudo tee -a "$BOOTCFG" >/dev/null
    echo "enabled watchdog in $BOOTCFG"
  fi
else
  echo "WARNING: no config.txt found; enable the watchdog manually."
fi
# systemd pets the watchdog. 14s stays under the BCM2835 hardware
# maximum (~15s) - a longer setting would reboot-loop the Pi.
sudo mkdir -p /etc/systemd/system.conf.d
sudo tee /etc/systemd/system.conf.d/99-tvmsg-watchdog.conf >/dev/null <<'EOF'
[Manager]
RuntimeWatchdogSec=14
RebootWatchdogSec=2min
EOF
# A kernel panic should reboot, not hang on a black screen.
echo 'kernel.panic=10' | sudo tee /etc/sysctl.d/90-tvmsg-panic.conf >/dev/null
sudo sysctl -w kernel.panic=10 >/dev/null || true
echo "watchdog + panic-reboot configured (active after reboot)"

echo "== 2. health-check timer (restarts a wedged service) =="
chmod +x tvmsg-health.sh
mkdir -p ~/.config/systemd/user
cat > ~/.config/systemd/user/tvmsg-health.service <<EOF
[Unit]
Description=TV Messenger health check

[Service]
Type=oneshot
ExecStart=$HOME/tv-messenger/tvmsg-health.sh
EOF
cat > ~/.config/systemd/user/tvmsg-health.timer <<'EOF'
[Unit]
Description=Run the TV Messenger health check every 2 minutes

[Timer]
OnBootSec=3min
OnUnitActiveSec=2min
Unit=tvmsg-health.service

[Install]
WantedBy=timers.target
EOF
systemctl --user daemon-reload
systemctl --user enable --now tvmsg-health.timer
echo "health timer running (first check ~3 min after boot)"

echo "== 3. fsck auto-repair at boot (no repair prompt hangs) =="
CMDLINE=""
for f in /boot/firmware/cmdline.txt /boot/cmdline.txt; do
  if [ -f "$f" ]; then CMDLINE="$f"; break; fi
done
if [ -n "$CMDLINE" ]; then
  if grep -q 'fsck.repair' "$CMDLINE"; then
    echo "fsck.repair already in $CMDLINE"
  else
    # cmdline.txt must stay a single line; append to that line.
    sudo sed -i 's/[[:space:]]*$/ fsck.repair=yes/' "$CMDLINE"
    echo "added fsck.repair=yes to $CMDLINE"
  fi
else
  echo "WARNING: no cmdline.txt found; add fsck.repair=yes manually."
fi

echo
echo "Done. REBOOT once to activate the watchdog and the fsck flag:"
echo "  sudo reboot"
echo "After the reboot, verify with:"
echo "  systemctl show -p RuntimeWatchdogUSec   (expect 14s)"
echo "  systemctl --user list-timers tvmsg-health.timer"
