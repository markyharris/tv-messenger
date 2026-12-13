# TV Messenger

**Big-text messages on the TV for someone who never sees their phone texts.**

A Raspberry Pi plugged into a spare HDMI input watches for messages.
When one arrives, it wakes the TV if needed, takes over the screen
using HDMI-CEC, and shows the message in huge text with a chime.
Afterward it hands the TV back to whatever was playing. The person
watching does nothing at all — no remote, no buttons, no app.

Built for my mom, who is hard of hearing and rarely notices texts.
Senders use the free [ntfy](https://ntfy.sh) app. There is no
subscription, no account, and no monthly fee.

Current version: **0.7.5** — a word filter stars out bad
words in messages and photo captions before they reach the
screen (whole-word matching, so innocent words are safe;
the admin page can add words or turn it off). Before that,
the ack button learned to survive a cold boot (0.7.4) and
the kernel's renumbered GPIO numbering (0.7.3), and the
admin page shows the Pi's IP address with a Shut down
button next to Reboot.
Before that, a big button on the case lets the viewer say
"I saw it": one press ends the showing early, the TV shows a
big "Got it!" so she can see the press took, hands the TV
back, and posts an ack to the family's phones (photo messages
arrived in 0.6.0, the "Now showing" admin panel in 0.6.1);
see the bench log in SPEC.md for what is verified where.

## What it looks like

Between messages, the idle screen is a quiet clock — the admin
address is shown so anyone standing at the TV can find the
settings page:

![The idle clock screen](docs/images/clock.jpg)

A text message takes the whole screen, in type sized to fill it:

![A text message on the TV](docs/images/message.jpg)

A photo message shows the photo with the sender and the caption:

![A photo message on the TV](docs/images/photo-message.jpg)

(The screens are the box's own display page, rendered; the
family in the photo is generated, not real people.)

## How it works

```
Sender's phone                ntfy.sh               The Pi (at the TV)
--------------                -------               -------------------
ntfy app          -------->   a private    -------> long-poll subscriber
(type, tap send)              topic                 in tvmsg.py
                                                          |
                                              HDMI-CEC: wake TV,
                                              switch input, show
                                              message + chime,
                                              switch back, restore
                                              standby if it woke it
```

- The Pi subscribes to a private ntfy topic. The topic name is a long
  random string — it is the only secret, and anyone who has it can
  post to the TV, so treat it like a password.
- The sender's name on screen comes from the ntfy message **Title**.
  No title falls back to a configurable default sender.
- CEC does the TV control: power on, active-source switch, and the
  return trip. Every TV brand handles the return differently, so the
  admin page includes a test ladder that finds the method your TV
  actually obeys and saves it per TV.

## Features

- **Three display modes** (admin-selectable):
  - *Repeat showings* — show, return, and repeat a configurable
    number of times with a gap between showings.
  - *Repeat only if the TV was off* — if the TV was already on, one
    showing (the viewer is probably right there); if the Pi had to
    wake it, the full repeat cycle.
  - *Show once and stay* — one showing that stays on screen until the
    viewer switches back herself, or a timer (5–120 min) restores
    things. At expiry the Pi asks the CEC bus who is showing; if the
    home source is back on screen it goes quiet instead of putting a
    TV she is now watching to sleep.
- **Chimes for hard-of-hearing viewers** — six presets (deep doorbell
  first, because age-related hearing loss takes the high notes
  first), with volume and note-length controls and a Play-on-TV
  audition button in the admin page.
- **Readable by design** — text auto-fits the screen at the largest
  size that fits, on curated dark backgrounds (admin-selectable)
  chosen to keep white text legible. Color emojis from the phone
  render in color.
- **Photo messages** — attach a photo to an ntfy message (or
  upload one from the admin page) and it fills the screen, with
  the sender's name and an optional caption along the bottom.
  Same chime and same display modes as text. JPEG, PNG, GIF and
  WebP show; a format the TV's browser cannot display falls back
  to a short text note, so the sender still gets through.
- **Now showing** — the top of the admin page mirrors what is
  on the TV right now: the current photo or the big text, with
  the sender's name, refreshing on its own. Handy for checking
  from another room that a message actually went up. (It mirrors
  the Pi's own screen — if someone switches the TV to another
  input, it still shows what the Pi is presenting on its input.)
- **Ack button** — an optional big button on the case lets the
  viewer say "I saw it." One press ends the showing early,
  the TV shows a big "Got it!" for a few seconds so she can
  see the press took, then it hands the TV back and posts
  an ack to the family's phones over the second ntfy topic
  ("Mom saw Mark's message: ...").
  A remote-control relay wired in parallel across the button
  lets her ack from a fob in her chair instead of walking to
  the TV.
- **Admin page** for everything: send a test message, timing, chime,
  screen background, TV/CEC setup with a bus scan and return-method
  ladder, ntfy settings, and system actions (update, reboot). No SSH
  needed after install.
- **Self-updating** — the box checks GitHub for newer code and flags
  it; updating is one button press in the admin page.
- **Rehoming without a keyboard** — if the box boots somewhere it
  cannot join a known Wi-Fi (new house, new router, renamed
  network), it broadcasts its own setup hotspot: join it from a
  phone, pick the new network from a list, type the password, and
  the box is home. Powered by Comitup; the install and a full
  rehearsal are HOWTO section 15, verified end to end on the
  original box.
- **Self-healing** — a hardware watchdog reboots a frozen Pi, a
  health timer restarts a wedged service (never mid-message), and
  the filesystem auto-repairs at boot instead of hanging on a prompt.
  See `resilience.sh`.
- **Two-way option** — a second ntfy topic lets the TV's owner send
  messages back to a phone (the Pi ignores that topic, so her own
  messages never appear on her own TV).
- **Discoverable** — serves a Project Finder fingerprint at
  `/api/status` (`{"device": "tv-messenger", ...}`).

## Hardware

- Raspberry Pi 3, 4, or 5 with a good wall power supply (never power
  it from the TV's USB port)
- microSD card, 16 GB or larger
- An HDMI cable to a **spare** TV input
- A TV with HDMI-CEC (nearly all TVs from the last 15 years; it goes
  by Anynet+, SimpLink, BRAVIA Sync, VIERA Link, or just "CEC")
- The viewer's normal source (streaming stick, cable box) on another
  input
- Optional, for the ack button: a big normally-open push button and
  a 10k resistor; add a 5 V remote-control relay (momentary mode)
  if she should ack from her chair

## Quick start

Full step-by-step instructions are in [HOWTO.md](HOWTO.md). The
short version:

1. Image Raspberry Pi OS Lite, boot, SSH in.
2. `sudo apt install -y git` (Lite does not ship git), clone this
   repo to `~/tv-messenger`.
3. Run `bash install.sh`, reboot once.
4. Open `http://tvmsg.local:8080/admin`, confirm the ntfy topics
   (the installer generated random ones and printed them), set the
   HDMI addresses for your setup, run the CEC ladder, pick a chime.
5. Install the ntfy app on each sender's phone, subscribe them to
   the topic, and send a test.
6. Recommended: install Comitup (HOWTO section 15) so the box can
   move to a new house or network later with no keyboard or
   monitor — it sets itself up from your phone.

## The admin page

One page, sections in plain language:

- **Now showing** — a live mirror of what is on the TV: the
  current photo or message, or a "Nothing showing right now"
  note when the Pi is idle.
- **Send** — type a message, or upload a photo, and put it on
  the TV now.
- **Timing** — display mode, time on screen, repeats and gap, stay
  timer, wake/standby behavior.
- **Chime** — preset picker with Play buttons, volume and length.
- **TV Setup** — CEC bus scan, power/take-screen test buttons, and
  the return-method ladder (four methods, most common first; test
  each and save the one your TV obeys).
- **Look** — screen background.
- **ntfy** — server and topic.
- **System** — version, update check and Update now, reboot,
  shut down, and the Project Finder fingerprint details.

## CEC notes (the part that varies by TV)

Taking the screen is easy; giving it back is where TVs differ. On
the bench Vizio, only the Routing Change broadcast worked — Set
Stream Path and Inactive Source were ignored. Other brands behave
differently, which is why the ladder exists: it tries, in order,

1. Routing Change broadcast
2. Set Stream Path
3. Wake the home source, then Set Stream Path
4. Inactive Source

and saves the winner for that TV. Returns are state-dependent: a
home source that fell asleep during a long showing may need the
wake-up poke the return path sends first.

## Resilience

An unattended box far from help has to heal itself:

- **Hardware watchdog** (systemd, 14 s) — a frozen or panicked Pi
  reboots itself. The value stays under the BCM2835's ~15 s hardware
  maximum; longer would reboot-loop.
- **Health timer** — every 2 minutes; restarts the message service
  only after 3 consecutive failed health probes, and never while a
  message is on screen.
- **fsck auto-repair** — `fsck.repair=yes` on the kernel command
  line, so a dirty filesystem fixes itself at boot instead of
  stopping at a prompt nobody can see.

The honest limit: if an SD card physically wears out, no software
heals it. The layers above prevent the common corruptions; a spare
pre-imaged card at the house is cheap insurance for the rest.

## Project layout

- `tvmsg.py` — the whole service: ntfy subscriber, CEC control,
  display page, admin page, self-updater.
- `install.sh` — packages, venv, systemd user services, audio
  default, and the resilience pass.
- `resilience.sh` — watchdog, health timer, fsck flag (also run by
  the installer; safe to re-run).
- `comitup.sh` — installs Comitup rehoming and names its setup
  hotspot (also run by the installer; safe to re-run).
- `tailscale.sh` — installs Tailscale and enrolls the box in
  your tailnet (deliberately *not* run by the installer —
  enrollment needs your account sign-in; safe to re-run).
- `tvmsg-health.sh` — the health probe used by the timer.
- `config.json.example` — every setting with defaults.
- `SPEC.md` — design notes and the full bench log.
- `HOWTO.md` — the step-by-step build and deploy guide.

## Privacy and security notes

- The ntfy topic name is a bearer secret. Use a long random topic
  (the HOWTO shows how), share it only with intended senders, and
  never commit it to a public repo — keep it in the box's local
  `config.json`, which is git-ignored.
- The admin page has no login; it assumes a trusted home LAN, which
  matches the family use case. Do not port-forward it. For remote
  access from your own home, put the box on your
  [Tailscale](https://tailscale.com) network instead — the HOWTO
  covers it — so the admin page stays reachable only from your
  devices.
- The Comitup setup hotspot (HOWTO section 15) is an open network
  while it exists — but it exists only while the box has no other
  network at all, and it serves only the setup page. Complete a
  setup promptly rather than leaving it broadcasting.

## Credits

Built on [ntfy](https://ntfy.sh) for transport,
[libCEC](https://github.com/Pulse-Eight/libcec) (`cec-client`) for
TV control, Flask for the service and admin, and cage + Chromium for
the kiosk display. Written for family use — share and adapt freely.
