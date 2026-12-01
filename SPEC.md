# TV Messenger — Spec v1

Started: Nov 27, 2026. Status: spec approved by Mark; bench build next.
Working name "TV Messenger" — rename freely; repo to be `markyharris/tv-messenger`
(Mark creates the GitHub repo; Buster cannot).

## Purpose

Brenda (Mark's mom, Peoria) often doesn't see texts on her phone and rarely
replies. This device puts Mark's messages on her TV screen, big, with a chime,
with **zero action required from her** and **zero monthly fee**. Her Roku
Streaming Stick setup stays exactly as it is.

## Design decision: input takeover, NOT overlay

A true overlay (drawing text on top of the Roku's live picture, JubileeTV-style)
was ruled out for a DIY build:

- The Roku's output to Netflix etc. is HDCP-encrypted HDMI; a downstream box
  cannot read the pixels to composite over them. JubileeTV does it with
  licensed repeater silicon.
- Real-time HDMI compositing needs FPGA-class hardware (the one open project,
  NeTV2, is a 2019 developer board, 1080p max, hard overlays only).
- A Pi has no HDMI input; capture-dongle workarounds add lag and lose quality.

Instead: the Pi lives on a **second HDMI input**. On a message it uses
**HDMI-CEC** to switch the TV to its own input, shows the message full-screen,
then switches back to the Roku input. Roku is never unplugged, reconfigured,
or relearned by Brenda.

Known compromise (accepted): during the hold time she is not seeing her show,
and the Roku keeps playing underneath, so she misses that chunk. Mitigations:
short default hold, optional repeats, chime so she looks up promptly.

## Hardware (bench unit — all already on hand)

- Raspberry Pi 3 Model B (boxed, element14 — Controllers drawer, Flagstaff
  inventory) + 32 GB microSD + 5 V / 2.5 A supply + HDMI cable.
- Deploy unit: same recipe per TV. No purchases needed for the bench build.
- Power from a wall adapter, always on — never TV USB (ports sleep with the TV).

## Wiring at the TV

- Roku Stick -> TV HDMI 1 (unchanged, exactly as today).
- TV Messenger Pi -> TV HDMI 2 (any free input).
- Pi on her home Wi-Fi (same network the logbook frame already uses).

## Behavior

Idle: Pi shows a quiet standby page on its own input only (clock + "No new
messages" + its admin address). Invisible while she watches Roku.

On message arrival:
1. Note TV power state and current input.
2. If TV off and "wake TV" is enabled: CEC power-on.
3. CEC: make the Pi the active source (TV switches to HDMI 2).
4. Play a chime through the TV speakers; show the message full-screen:
   "Message from Mark", the text in auto-fit huge type, time received.
5. Hold for the configured time (default 3 min).
6. Optional repeats: re-show after a gap (default: 2 repeats, 10 min apart)
   unless the message is marked one-shot.
7. Switch back to the home (Roku) input. If the Pi woke the TV and
   "return to standby" is enabled, put the TV back to standby.

## Sending paths

1. **Mark's phone:** ntfy app -> private topic (long random topic name is the
   only secret; stored in device config, never in the repo). Works from
   anywhere, no Buster involvement.
2. **Buster:** the every-other-day morning-text routine can also POST the same
   text to the topic — config flag, default OFF until Mark enables it.
3. **Admin page:** "Send a test message" box (LAN).
4. **Local API:** `POST /message {"text": "...", "from": "Mark"}` on the LAN
   for bench testing.

ntfy.sh public server is free with no account. Privacy note: anyone holding
the topic name could read/post — acceptable for family messages; self-hosting
ntfy is a v2 option if Mark wants it.

## Software

- Raspberry Pi OS Lite (Bookworm) — no desktop. Display via `cage` (Wayland
  kiosk compositor) running Chromium in kiosk mode against the local message
  page: full HTML/CSS text layout without the desktop's weight. Fallback if
  Chromium is sluggish on the 3B: a pygame/KMSDRM framebuffer renderer
  (Pillow-rendered pages, no browser at all).
- Message service in Python: ntfy long-poll subscriber, local HTTP API,
  message queue/state, CEC driver.
- CEC via `cec-utils` (`cec-client`, Pulse-Eight libCEC — the Pi's HDMI CEC
  is hardware-supported). Key operations: power status poll, power on,
  active-source broadcast for the Pi's physical address, Set Stream Path to
  the home input's physical address on return. Physical addresses are config
  (which HDMI port the Pi and the Roku each occupy).
- Config file on the device (JSON), edited through the admin page:
  home input physical address, Pi physical address, hold minutes (slider
  1–15), repeat count (slider 0–3), repeat gap minutes (slider 1–30),
  toggles for wake TV / return to standby / chime / Buster morning-text feed,
  ntfy topic, display name ("Mark").

## Standing build rules (Mark's, applied from the start)

- **Rehoming:** Comitup — move to a new Wi-Fi/owner with no keyboard/monitor.
- **Update available:** checks its GitHub repo; admin page flags it; the
  Update now press is the owner's (git pull + restart).
- **Admin page** at `http://tvmsg.local:8080`, painter-clock v24 pattern:
  project icon as favicon and beside the title, headed sections with a
  different accent color each, sliders with live readouts for range values,
  every action returns to the admin page, reboot via an auto-refreshing page.
- **Announces its address:** fixed mDNS hostname `tvmsg`; the idle page shows
  the admin address whenever anyone lands on the Pi's input.
- **Project Finder:** `/api/status` returns
  `{"device": "tv-messenger", ...}` and a recognizer is added to
  `~/workspace/project-finder/project_finder.py` as part of the build.

## Bench plan (Flagstaff first, in order)

1. Flash Pi OS, boot the 3B, Comitup-join Mark's home Wi-Fi.
2. **CEC feasibility gate** on Mark's TV: `cec-client` scan; power the TV
   on/off; switch to the Pi input and back to the Roku input from the
   command line. Everything else is easy if this works; if CEC is dead on
   the bench TV, try another TV before concluding anything (CEC must be
   enabled in the TV's settings — Samsung "Anynet+", LG "SimpLink", Sony
   "BRAVIA Sync", Vizio/TCL "CEC").
3. Kiosk display page + message service; local API test message.
4. ntfy end-to-end from Mark's phone.
5. Full cycle: Roku playing -> message -> takeover -> auto-return.
6. Admin page, Project Finder recognizer, update checker.
7. Deploy: Peoria, Brenda's main TV — enable CEC in her TV settings, record
   TV brand/model and which HDMI port the Roku is on, install, test a
   message sent from Flagstaff.

## Open questions

- Brenda's main TV brand/model (CEC support and its menu name), and whether
  it has a free HDMI port.
- Which HDMI port her Roku Stick is on (needed for the return-home config).
- Chime loudness / whether read-aloud would help (her hearing) — v2.
- Is the ntfy public-topic privacy tradeoff OK, or self-host later?

## Bench log

**Nov 27, 2026 — CEC gate PASSED** (Flagstaff test TV, Vizio). Pi 3B,
hostname and user both `tvmsg`, Pi OS Lite, `cec-utils`. Pi on HDMI 2
(physical 2.0.0.0, logical 1, "Recorder 1"); Fire TV Stick on HDMI 1
(physical 1.0.0.0, logical 4) as the home-source stand-in for Brenda's Roku.
Proven commands, all via `echo '<cmd>' | cec-client -s -d 1`:

- `standby 0` — TV powers off.
- `on 0` — TV powers on and lands on its home/last input (HDMI 1); it does
  NOT jump to the Pi. The takeover therefore needs the explicit `as` step.
- `as` — TV switches to the Pi (HDMI 2).
- Return home: Set Stream Path to the TV (`tx 10:86:10:00`) was IGNORED by
  the Vizio, and Inactive Source (`tx 10:9D:20:00`) was also ignored. What
  works is the **Routing Change broadcast**:
  `tx 1F:80:20:00:10:00` — opcode 0x80, operands = Pi physical address ->
  home physical address. The service builds this frame from config
  (`pi_phys`, `home_phys`); both addresses are per-TV config.

**Nov 27, 2026 (later) — v0.1.0 installed; full cycle PASSED after three
fixes, now in v0.1.2:**

- **Kiosk crash loop:** cage as a systemd *user* service has no seat and
  exits in ~100 ms. Fix: `seatd` (apt), `usermod -aG seat tvmsg`, reboot.
  After that the kiosk came up unattended at boot showing the idle page.
  install.sh now does this; first install needs the one reboot.
- **Chime silent, part 1 (audio route):** Pi OS Lite defaults ALSA to
  card 0 (bcm2835 headphone jack); HDMI is card 1 (`vc4hdmi`). Fix:
  `~/.asoundrc` with `defaults.pcm.card 1` / `defaults.ctl.card 1` —
  speaker-test tone then came out of the TV. install.sh detects the vc4
  card number and writes this, and also passes Chromium
  `--alsa-output-device=plughw:N,0`.
- **Chime silent, part 2 (player):** with the route fixed, the WebAudio
  oscillator chime in kiosk Chromium still did not sound. v0.1.2 replaces
  it with a server-generated `/chime.wav` played by an `<audio>` element.
  (Bench verification of the v0.1.2 chime is the next step.)
- **Return-home is state-dependent:** the first service cycle's return
  did not take (home source had fallen asleep during the 3-minute hold);
  the retest with the Fire TV freshly awake returned cleanly. v0.1.2
  pokes the home source awake before routing back: User Control Pressed
  Play + Released to `home_logical` (config, default 4), 1 s before the
  Routing Change frame. Gated by `wake_home_on_return` (default true).
- **Bench trap:** a `curl -s` POST sent in the same breath as
  `systemctl --user restart tvmsg` silently missed the restarting
  service (connection refused, hidden by `-s`). Verify POSTs by their
  JSON reply, not by assumption.
- Full cycle verified end to end Nov 27 evening: takeover, huge-type
  display, return to HDMI 1 after the hold.
- **Installer trap (same night):** the bench Pi actually runs Pi OS
  **Trixie**, where the seatd socket group is not `seat` (Debian uses
  `_seatd`); `usermod -aG seat` failed and `set -e` aborted install.sh
  mid-run — after the git pull but before the service restart, leaving
  old code running and looking like "the update broke switching" (the
  "no switch" was compounded by the still-running earlier cycle's
  repeat gap). install.sh now tries both group names and never aborts
  over group membership. Lesson: steps that can legitimately differ
  per-distro get `|| true` and a warning, not a hard exit.

## v2 ideas (not v1)

- Text-to-speech read-aloud of the message (Piper) through the TV speakers.
- Photo messages (family pictures full-screen). **APPROVED as
  v0.6.0 by Mark Nov 29, 2026 — queued behind the ledwall Pi
  recovery; build once the wall is running again.** Plan: primary
  path is the ntfy photo attachment (subscriber downloads the
  attachment when a message carries one; senders use the same apps
  as text — Mark's phone from anywhere, Kim via the Safari web
  app); admin-page upload as a secondary path if cheap. Display:
  photo full-screen with the sender name and an optional caption
  along the bottom, same chime and the same display modes
  (repeat / repeat_if_off / stay) as text. Bench-test in Flagstaff
  before the Peoria deploy, like every other feature.
- IR blaster fallback if CEC fails on her TV (JubileeTV ships one for this).
- One Pi per additional TV, same ntfy topic with per-TV subtopics.
- Self-hosted ntfy on the logbook frame Pi already at her house.
- **TV-off path PASSED end to end (Nov 28, 2026 morning):** with the
  bench TV in standby, a posted message woke it, displayed, returned
  to HDMI 1, repeated twice more on the configured gaps, and after the
  final return the TV put itself back to standby (~08:20). Every CEC
  behavior in this spec is now bench-proven.
- **v0.2.0 (Nov 28, 2026): admin page + chime picker + batched return.**
  Admin at /admin (painter-clock v24 pattern): Send a message; Timing
  sliders; Chime presets with Play-on-TV audition plus volume and
  note-length sliders; TV Setup with a CEC bus scan, power/takeover
  test buttons, and the return methods as a ranked ladder with Test
  buttons — the winner is saved per TV as `return_method`, and
  `return_home()` dispatches on it; ntfy settings; System with an
  update checker (compares VERSION against the GitHub repo, flag only)
  and Update now via a `tvmsg-update.service` oneshot (git pull +
  restart), plus a Pi reboot button (sudoers rule installed for
  `systemctl reboot`). The return sequence is batched: wake poke in
  one cec-client session, return frame in one more (was three separate
  sessions and ~10 s of lag). install.sh no longer passes
  `--alsa-output-device` to Chromium — that flag is the prime suspect
  for the silent v0.1.3 chime; audio follows the .asoundrc HDMI
  default. Project Finder recognizes `"device": "tv-messenger"`.
  Bench verification pending: chime loudness in the room, return lag,
  admin walk-through on the Vizio.
- **Font auto-fit bug (Nov 28, 2026):** long messages rendered at
  full size and overflowed — the display page's text box is a flex
  item whose automatic minimum height let it grow past the screen, so
  the shrink-to-fit check never saw overflow. Short bench messages
  never triggered it; a long phone message did. Fixed v0.2.1
  (min-height: 0 + overflow hidden on the text box, fit floor 1.2vw);
  verified on the bench TV the same morning.
- **ntfy replay window (v0.2.2, Nov 28, 2026):** two sends made while
  the service was restarting for the v0.2.1 update never arrived —
  ntfy does not replay to a fresh /json subscription. The subscriber
  now passes since=<now-120s> on every (re)connect, dedupes by
  message id, and drops events older than 10 minutes, so restarts
  and network blips cannot swallow a message and old ones are never
  re-shown. Stub-server tested (fresh/dup/stale/fresh sequence).
- **Three display modes (v0.3.0, Nov 28, 2026; Mark's design):** the
  admin Timing section picks `display_mode`. `repeat` = the original
  cycle. `repeat_if_off` = if the TV was already on, one showing only
  (she is probably right there); if the Pi woke it, the full repeat
  cycle. `stay` = one showing that stays on screen until she switches
  back herself or `stay_minutes` (default 30) expires; a new message
  during a stay updates the text in place and restarts the timer. At
  stay expiry the Pi probes the bus with Request Active Source
  (tx 1F:85): if the home source positively answers with an Active
  Source frame, the Pi goes quiet (no return frame, no standby);
  silence means it does the full restore. The probe is best-effort —
  if it never fires on a given TV, stay degrades to always-restore.
  Sandbox dry-run verified all three cycles (takeover/return counts);
  the probe's reply parsing needs a live bench verdict.
- **Look update (v0.4.0, Nov 28, 2026):** admin Look section picks
  `bg_style` from six curated dark backgrounds (Black, Midnight Blue,
  Deep Plum, Forest, Wine, Slate — gradients chosen so the huge white
  text stays readable; a soft text shadow helps). The choice rides
  /state, so the kiosk applies it live within a poll cycle, no reload.
  install.sh adds fonts-noto-color-emoji so emojis sent from a phone
  render in color in Chromium (Pi OS Lite does not always ship it).
  Bench check: pick a background and watch the idle screen change;
  send a message containing an emoji from the phone.
- **Mom -> Mark direction (no code, Nov 28, 2026):** a second ntfy
  topic exists for Brenda to send to Mark's phone (he subscribes in
  his app; the Pi does NOT subscribe, so her messages never appear on
  her own TV). Topic names live outside this repo. ntfy has an
  official iOS app, so her phone platform does not matter; iOS pushes
  relay via ntfy.sh/APNs, which is another reason to stay on ntfy.sh.
- **Tiny-text bug + fix (v0.4.1, Nov 28, 2026):** a short message
  rendered at the minimum font size. Cause: the shrink-to-fit loop
  measured the #text flex container itself; with a centered flex
  item its reported scroll size does not shrink reliably, so the
  loop bottomed out at the floor (earlier messages escaped on
  layout timing). Fix: the text now lives in an inner block
  (#textIn) measured against the outer box, fitting runs on the
  next animation frame after the screen flips (never on unsettled
  layout), a zero-dimension reading skips the fit instead of
  trusting it, and every showing start re-fits, not just text
  changes. Bench verdict pending (short + long message).
- **Stay mode verdict (Nov 28, 2026):** PASSED end to end on the
  bench — the message held the full 30 minutes and the TV was back
  on HDMI 1 on its own at expiry. The switched-back-mid-stay probe
  sub-case was not exercised; the always-restore fallback covers it.
- **Resilience pass (v0.5.0, Nov 28, 2026; Mark approved layers
  1-3):** resilience.sh (also run at the end of install.sh) sets up
  (1) the BCM2835 hardware watchdog via systemd
  (RuntimeWatchdogSec=14 — under the ~15 s hardware max; longer
  would reboot-loop) plus kernel.panic=10 for panic-reboot,
  (2) tvmsg-health.timer every 2 min running tvmsg-health.sh, which
  restarts tvmsg.service only after 3 consecutive failed /health
  probes and never while a message is showing (strike counter
  sandbox-tested with a mock systemctl), and (3) fsck.repair=yes
  appended to the kernel cmdline so a dirty filesystem self-repairs
  at boot instead of hanging on a prompt. Watchdog and fsck flag
  activate on the reboot after running the script. NOT built:
  read-only overlay root (Mark to decide with fresh eyes — it
  changes how config/updates persist) and the daily heartbeat
  (needs Mark subscribed to a health topic to be useful).
- **Remote access decision (Nov 28, 2026):** the admin page is
  LAN-only by design (no login — never port-forward it), so from
  Flagstaff it is unreachable once the Pi is in Peoria; ntfy remains
  the anywhere sending path. Mark approved adding Tailscale to the
  deploy plan: install and sign in on-site, note the 100.x address,
  and verify the admin page loads from his phone with Wi-Fi off
  before leaving. Documented in HOWTO section 12 + deploy checklist
  and in the README security notes (docs commit after 1cbffba).
- **Kim's sender test (Nov 28, 2026):** Kim subscribed from her
  iPhone and could see the message history, but the iOS ntfy app
  has no compose box — its menu offers only a canned "Send test
  notification" (which she sent successfully; the publish path from
  her phone works). Real messages from an iPhone go through the
  ntfy web app in Safari (message box + Title field; Add to Home
  Screen). HOWTO section 9 now documents this. Whether her test
  notification displayed on the bench TV was not separately
  confirmed; the topic publish path from her phone is proven.
- **Photo messages (v0.6.0, Nov 30, 2026; approved by Mark
  Nov 29, built once the ledwall Pi was running again):** an
  ntfy message carrying an image attachment now shows the
  photo full-screen. The subscriber downloads the attachment
  the moment the event arrives (ntfy attachment URLs expire),
  the message body becomes the caption (dropped when it is
  just the file name, which some clients send in place of a
  caption), and the Title still sets the sender name. On
  screen: the photo fills the display (object-fit contain
  over the chosen background) with "Photo from {sender}" and
  the caption along the bottom - the same chime and the same
  three display modes as text, because the caption rides the
  existing text slot and the cycle code is untouched. Format
  gate is by magic bytes, not the declared type: JPEG, PNG,
  GIF and WebP show; anything else (HEIC included) falls back
  to the caption as a plain text message, or a short "could
  not show it" note when there is no caption. 15 MB cap
  (ntfy.sh's own attachment limit); the photo is held in
  memory only and served from /photo keyed by a sequence
  number. Secondary path: the admin Send section takes an
  uploaded photo (multipart form, same validation), since it
  fit the existing patterns cheaply. Sandbox-tested with
  DRYRUN CEC, a stub attachment server and the Flask test
  client - 50 checks: sniffing, size/format rejection,
  /state shape, /photo bytes and headers, admin upload, the
  ntfy paths (photo, file-name body, dead URL, HEIC,
  non-image attachment, plain text) and a stay-mode in-place
  photo swap with the stay timer restarted. Bench-pending on
  the Pi and TV: a real phone photo end to end (Mark's
  Android ntfy app and Kim's Safari web app), the photo's
  look on the real screen (letterboxing, caption size),
  chime sync with a photo, and a large phone photo's
  download time on the 3B.
- **Now showing panel (v0.6.1, Nov 30, 2026):** the top of
  the admin page mirrors what the Pi is presenting. A photo
  shows as the photo itself (fetched from /photo, keyed by
  sequence number, the way the display page does it) with
  "Photo from {sender}" and the caption; a text message
  shows in the TV's big-text style with "Message from
  {sender}"; both sit over the configured background, and
  when nothing is showing the panel reads "Nothing showing
  right now." The panel polls /state every 1.5 s - the same
  endpoint and interval the display page uses - and keys on
  `showing`, so in a repeat gap (TV handed back, Pi idle)
  it reads idle too, exactly like the Pi's own screen. It
  is a replica of the Pi's display state, not a picture of
  the TV: if someone switches the TV to another input, the
  panel still shows what the Pi is presenting on its own
  input. No cycle, chime or display-mode code touched; no
  new config. Sandbox-tested with DRYRUN CEC and the Flask
  test client: the panel and its poll wiring render in the
  admin page, the /state data behind all three states
  (idle, text showing, photo showing) checks out over HTTP,
  and the full v0.6.0 suite passes against 0.6.1 (version
  expectation updated) - 59 checks in all. Bench-pending:
  the side-by-side check (send a text and a photo and watch
  the admin panel and the real TV agree) and the panel's
  look in a phone browser.
- **Ack button (v0.7.0, Dec 1, 2026; Mark's idea, approved
  the same day):** a big push button on the case lets Mom
  say "I saw it." Wiring: a normally-open button between
  GPIO 17 (physical pin 11) and ground (pin 9), with a 10k
  pull-up resistor from GPIO 17 to 3.3V (pin 1); the
  software also asks pinctrl for the internal pull-up, as a
  bonus. A remote-control relay's normally-open contacts
  wire across the same two points (also Mark's idea), so a
  fob press from her chair is the same signal; the relay
  must be in momentary (jog) mode and its contacts dry.
  One press while a message is on its cycle ends the cycle
  early - the TV runs its normal return-home (plus standby
  restore if the Pi woke it), remaining showings are
  cancelled - and an ack is published to a new config key,
  ack_topic (the Mom-to-family topic), reading e.g.
  'Mom saw Mark's message: "..."' or 'Mom saw the photo
  from Kim: "..."'. A press with nothing on a cycle is
  ignored, and a new message arriving mid-cycle cancels a
  pending dismiss, so it is never thrown away unseen.
  Implementation: stdlib only - sysfs GPIO polled every
  50 ms (the self-updater cannot install packages, and the
  venv has no system site-packages, so gpiozero was never
  an option) - with a debounced, edge-triggered watcher:
  a press fires once, after the level is stable, and not
  again until a stable release, so a held button or a
  relay left in toggle mode cannot ack twice. The cycle's
  hold, gap and stay waits moved onto a threading.Event so
  a press lands within moments. Any GPIO failure disables
  the button with a log line and changes nothing else.
  Admin: ack topic, GPIO number and an enable checkbox
  join the ntfy section, which also shows the watcher's
  state and the last ack time; /state carries last_ack and
  /api/status carries the button state. Sandbox suite:
  39 checks (dismiss in hold, gap and stay modes;
  new-message-cancels-dismiss; publish paths including
  failure; watcher bounce, hold and re-press; admin
  round-trip; the photo flow) - all passing. Bench-pending:
  the physical button and relay on the real Pi (including
  the gpio-group question - if the export is refused, the
  log names the fix), the ack arriving on Mark's phone,
  and the TV returning early on a press.
- **Ack feedback frame (v0.7.1, Dec 1, 2026; Mark's
  requirement the same day):** a press must be visibly
  confirmed on the TV itself, so she knows the switch
  took. When a showing is ended by the button (or the
  fob relay), the cycle now holds a big green check +
  "Got it!" + "Your show is coming back" frame for
  3.5 s (ACK_FEEDBACK_SECONDS - long enough for two
  1.5 s display-page polls) before running the normal
  return-home. /state carries a "feedback" flag; the
  display page renders the frame ahead of both the
  message and the idle clock. No frame for a press
  during the repeat gap (the TV is already back on her
  program then) or when she has already switched back
  herself in stay mode. Sandbox suite: the 39 v0.7.0
  checks plus 12 feedback checks (frame up on a hold
  press and in stay mode, none on a natural cycle end
  or a gap press, display page carries the frame) -
  51 passing. Bench-pending: the frame's look on the
  real TV, alongside the v0.7.0 bench items.
- **Admin IP + shutdown (v0.7.2, Dec 1, 2026; Mark's
  request):** the admin page header shows the Pi's LAN
  address (lan_ip() - the UDP-connect trick, no traffic
  sent; also carried in /api/status as "ip", and the
  System section spells out the full admin URL), and
  System gains a Shut down button beside Reboot, behind
  a confirm prompt - it is the one admin action that
  cannot be undone from the couch, since the Pi stays
  off until its power is cycled. The route checks the
  sudoers grant first (`sudo -n -l ... poweroff`): a Pi
  installed before v0.7.2 holds only the reboot grant,
  so rather than claim a shutdown that will not happen,
  it shows the one-time two-line fix. install.sh now
  grants reboot and poweroff together. Same session:
  Project Finder did not list this Pi at all. Leading
  diagnosis: Wi-Fi power saving - its first ping reply
  took 610 ms against 5-25 ms for the rest, and the
  finder's single 0.6 s connect probe can time out
  before a sleeping radio wakes. The finder now tries
  each port twice (0.3 s pause between tries); the
  Pi-side fix is the standing one, powersave off on the
  Wi-Fi profile (HOWTO §13). Sandbox suite: 22 checks
  (IP in the header, /api/status and the System address
  line; shutdown in both grant states - setup page and
  no attempt without the grant, poweroff issued with
  it) - all passing; the v0.7.0 suite passes except its
  two version pins. Bench-pending: the IP readout and
  a real shutdown on the Pi, the powersave fix, and
  the finder listing the box.
- **Button GPIO numbering fix (v0.7.3, Dec 1, 2026;
  bench find):** the first live ack-button test failed -
  the watcher died at startup with `GPIO 17 setup failed
  ([Errno 22] Invalid argument)`. The bench Pi's kernel
  gives the SoC gpiochip (pinctrl-bcm2835) base 512
  (measured on the box), so BCM 17 is sysfs 529 and
  exporting the bare 17 is invalid. _sysfs_level_fn now
  resolves the number through _sysfs_number (the pinctrl-
  chip's base + the BCM pin, bare pin as fallback), and
  the failure line's fix hint is errno-aware (13 = gpio
  group; anything else = pin claimed). Same push corrects
  HOWTO's log command: Pi OS keeps one shared journal, so
  `journalctl --user` finds nothing - the working form is
  `sudo journalctl _SYSTEMD_USER_UNIT=tvmsg.service`.
  Sandbox suite: 11 checks (numbering on Pi 3 / Pi 5 /
  base-0 / fallback trees, full level-fn setup against a
  fake pre-exported pin) - all passing; the v0.7.2 suite
  passes except its two version pins. Bench-pending:
  Update now on the Pi, watcher up, press test. (The pin
  also read 0 at rest once readable - NC-pair vs pull-up
  still to be sorted at the bench.)
- **Button boot-race fix (v0.7.4, Dec 1, 2026; bench
  find):** with 0.7.3 the watcher resolved sysfs 529 but
  died at a cold boot with `Errno 13 Permission denied:
  '.../gpio529/direction'` - it writes the direction file
  a moment before udev hands the pin's files to the gpio
  group. A warm service restart works; _open_input now
  retries an EACCES for up to SETUP_RETRY_SECONDS (3 s)
  before believing it. Sandbox suite: 6 checks (denial
  simulated by patching the module's open - the sandbox
  runs as root, where chmod cannot deny; a handover at
  0.4 s is ridden out, a persistent denial gives up
  promptly) - all passing; earlier suites pass except
  their version pins. The same bench session closed the
  wiring question: the button pair was one pin position
  off (no ground); corrected, the value trace reads 1 at
  rest, 0 while held. Bench-pending: warm-restart press
  test, then Update now to 0.7.4 and a cold-boot watcher
  check. (All three closed the same afternoon: the press
  test showed the "Got it!" frame and return-home, the
  ack published and reached Mark's phone, and a cold
  boot brought the watcher up unaided at 14:29.)
- **Word filter (v0.7.5, Dec 1, 2026; Mark's pick -
  star out, don't block):** shown text (message bodies
  and photo captions) passes through censor_text() in
  _install, the single funnel for every source (ntfy,
  admin Send, photo upload). Built-in list of ~57 stems,
  whole-word matching with a small suffix set (one stem
  covers fuck/fucking/fucker); innocent containers
  (hello, class, peacock, cocktail) verified untouched.
  Disguises (f*ck, l33t) are deliberately out of scope -
  a net for family slips. Config: filter_on (default
  true) and filter_extra (comma-separated additions),
  both in the admin ntfy section, effective on the next
  message with no restart. A censoring install logs
  "filter: starred bad word(s) in a text/photo". Sandbox
  suite: 23 checks (unit, Scunthorpe set, shown-text and
  caption flow, off switch, admin render + save) - all
  passing. Bench-pending: Update now and a salty test
  message.
