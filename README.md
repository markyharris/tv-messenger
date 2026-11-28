# TV Messenger

Put Mark's messages on his mom's TV — big text, a chime, no action needed
from her, no monthly fee.

A Raspberry Pi sits on a spare HDMI input of the TV. When a message
arrives, the Pi uses HDMI-CEC to switch the TV to its input, shows the
message full-screen, holds it, optionally repeats it, then routes the TV
back to the home input (her Roku, which is never touched or reconfigured).
If the TV was off, the Pi can wake it for the message and put it back to
sleep afterwards. Design notes and the bench log live in `SPEC.md`.

## Hardware

- Raspberry Pi 3 Model B (any Pi with HDMI + CEC should work), 32 GB
  microSD, 5 V / 2.5 A supply, HDMI cable, stick-on heatsink for the SoC.
- Pi on wall power (always on), plugged into any free TV HDMI input.
- The home source (Roku etc.) stays on its own input, untouched.

## Install (Raspberry Pi OS Lite, Bookworm)

```bash
git clone https://github.com/markyharris/tv-messenger.git ~/tv-messenger
cd ~/tv-messenger
bash install.sh
```

`install.sh` installs `cec-utils`, `cage`, `chromium`, builds a Python
venv (Flask), seeds `config.json` from the example, and registers two
systemd user services: `tvmsg.service` (message service, port 8080) and
`tvmsg-kiosk.service` (fullscreen display). Edit `config.json` first —
see below. Comitup (Wi-Fi rehoming) is a separate step; see `SPEC.md`.

## Sending a message

- **Phone:** install the ntfy app, subscribe to the private topic named
  in `config.json`, and publish to it. The topic name is the only secret —
  never commit it.
- **LAN API:**
  `curl -X POST localhost:8080/message -H 'Content-Type: application/json' -d '{"text":"Hi Mom","sender":"Mark"}'`
- **Buster:** the morning-text routine can dual-send to the same topic
  (off until enabled).

## Config (`config.json`, never committed)

| Key | Meaning |
|---|---|
| `pi_phys` / `home_phys` | HDMI physical addresses, e.g. `2.0.0.0` = HDMI 2 |
| `hold_minutes` | How long each showing stays up |
| `repeats` / `repeat_gap_minutes` | Extra showings and the gap between them |
| `wake_tv` / `return_to_standby` | Power behavior when the TV is off |
| `chime` | Two-tone chime when a message appears |
| `ntfy_topic` / `ntfy_server` | Private push topic (empty disables ntfy) |
| `default_sender` | Name shown when a message has no sender |

## CEC notes (bench-proven, Vizio)

Power (`on 0` / `standby 0`) and Active Source (`as`) work as expected.
Returning home uses a **Routing Change broadcast** built from the two
physical addresses (`tx 1F:80:<pi>:<home>`) — Set Stream Path and
Inactive Source were ignored by the test TV. Other brands may differ;
run the four-command routine in `SPEC.md` on each new TV and record what
it obeys in the bench log.

## Status

v0.1: message service, kiosk display, ntfy + LAN send paths, CEC cycle,
`/api/status` fingerprint for Project Finder. Admin page, update
checker, and the Project Finder recognizer are the next phase.
