# TV Messenger — Build and Deploy HOWTO

Build your own TV Messenger: a Raspberry Pi that puts family
messages on a TV in huge text, for someone who misses phone texts.
Start to finish is about an hour, plus whatever time your TV's CEC
personality takes to figure out (the admin page does most of that
work for you).

Everything here was learned on a real bench build; the
troubleshooting section at the end is the list of things that
actually went wrong, so you can skip them.

## 1. What you need

- Raspberry Pi 3, 4, or 5, with its proper wall power supply
  (5 V / 2.5 A or better). **Power it from the wall, never from the
  TV's USB port** — TV USB ports sleep with the TV, and a Pi that
  loses power mid-write is how SD cards get corrupted.
- microSD card, 16 GB or larger (a name-brand card; this box writes
  little, but cheap cards are the number one failure).
- HDMI cable.
- A TV with HDMI-CEC and one **free** HDMI input. CEC is called
  different things: Samsung *Anynet+*, LG *SimpLink*, Sony *BRAVIA
  Sync*, Panasonic *VIERA Link*, Vizio/TCL just *CEC*.
- The viewer's usual source (Roku, Fire TV, cable box) on its own
  input, left exactly as it is.
- Your home Wi-Fi, and a computer for the setup steps.

## 2. Image the SD card

1. Use Raspberry Pi Imager with **Raspberry Pi OS Lite** (64-bit).
2. In the Imager's settings, set:
   - Hostname: `tvmsg`
   - Username: `tvmsg`, with a password you keep
   - Your Wi-Fi name and password
   - Enable SSH
3. Write the card, put it in the Pi, plug the Pi into the TV's spare
   HDMI input and into wall power, and turn the TV on once so the Pi
   is discovered on the CEC bus.

From here on, everything is over SSH or the admin web page — the Pi
never needs a keyboard again.

## 3. Install the software

```bash
ssh tvmsg@tvmsg.local
sudo apt install -y git
git clone https://github.com/markyharris/tv-messenger.git ~/tv-messenger
cd ~/tv-messenger
bash install.sh
sudo reboot
```

Notes that matter:

- Raspberry Pi OS **Lite does not include git** — that is why the
  first `apt install` line exists. Without it the clone fails.
- `install.sh` installs the packages (including `cec-utils`, `cage`,
  Chromium, and the color emoji font), builds the Python venv,
  points the default sound output at the TV's HDMI card, registers
  the services, and runs the resilience setup at the end.
- The **reboot is required** on a first install: the kiosk service
  needs a group membership that only takes effect after one.

## 4. Turn on CEC on the TV

CEC is often **off by default**. Find it in the TV's settings (look
under System, Devices, or HDMI settings; search the menu for the
brand name from step 1) and enable it. While you are in the menus,
note which input the streaming stick uses (usually HDMI 1) and which
one the Pi is on (HDMI 2 here) — the admin page wants those as
*physical addresses*: HDMI 1 is `1.0.0.0`, HDMI 2 is `2.0.0.0`, and
so on.

## 5. First configuration (admin page)

Open `http://tvmsg.local:8080/admin` from any browser on the same
network. The top of the page is the **Now showing** panel — a live
mirror of what is on the TV (the current photo or message, or
"Nothing showing right now"), handy for confirming from another
room that a message went up.

1. **ntfy section:** invent your topic. It must be long and random —
   it is effectively the password to the TV. A good pattern is
   `tvmsg-` plus 20 random hex characters; on any Linux box,
   `echo tvmsg-$(openssl rand -hex 10)` makes one. Paste it in and
   save. **Keep it private and never put it in a public place.**
2. **TV Setup section:** set the Pi's physical address and the home
   source's physical address to match your inputs, and save.
3. Run the **CEC bus scan** on the same section — it lists what the
   TV sees on the bus and confirms the Pi is talking.
4. Try the **Take screen** test button: the TV should switch to the
   Pi's input (you will see a clock and "No new messages").

## 6. Find your TV's return method (the ladder)

Taking the screen is standardized; giving it back is not. The TV
Setup section has four return methods with Test buttons, ranked most
common first:

1. Routing Change broadcast
2. Set Stream Path
3. Wake source + Set Stream Path
4. Inactive Source

With the TV showing the Pi's screen, press each method's **Test**
button in order until the TV switches back to the home source. Save
the winner in the same section — it is stored per TV, and the box
uses it for every return from then on. On the bench Vizio only
method 1 worked; your TV may differ, and that is expected.

Then test the full power path once: turn the TV off, send a test
message from the admin Send section, and watch the whole cycle —
TV wakes, message shows, TV returns home, and (if it was off and
"return to standby" is on) the TV turns itself back off.

## 7. Pick a chime the viewer can actually hear

In the **Chime** section, each preset has a Play button that plays
it on the TV. Age-related hearing loss removes high frequencies
first, so start with **Deep Doorbell** and work down the list with
the actual viewer in the room if you can. Set the volume and note
length, save, and confirm with a real message — the chime plays when
a showing starts.

## 8. Choose a display mode

In **Timing**, pick how messages behave (see the README for the
full descriptions):

- Someone is usually home and watching: **Repeat only if the TV was
  off** is the gentle default.
- The viewer often misses things entirely: **Repeat showings** with
  2 repeats and a 10-minute gap.
- The viewer hates being interrupted and will switch back herself:
  **Show once and stay**, 30 minutes.

Also pick a screen background in **Look** — Midnight Blue is a good
default — and send a message with an emoji in it to confirm the
emojis show in color.

## 9. Set up the senders

For each person who may send (keep the list short — anyone with the
topic can put text on the TV):

1. Install the free **ntfy** app (App Store or Play Store; there is
   an official app for both iPhone and Android).
2. In the app, subscribe to your topic (the + button; the server
   stays `ntfy.sh`).
3. To send: open the topic, write the message, and put **your name
   in the Title field** — the TV shows "Message from {Title}", and a
   blank title falls back to the default sender name.
4. Send a test and watch it land on the TV.

**Photos:** attach a photo to the message the same way — in the
ntfy app (or the Safari web app on an iPhone) use the attach
button, add a caption if you like, and keep your name in the
Title. The photo fills the TV screen with "Photo from {Title}"
and the caption along the bottom, with the same chime and
timing as a text message. JPEG, PNG, GIF and WebP work. A
format the TV's browser cannot display (some phones shoot
HEIC) cannot be shown; the TV puts up a short note instead, so
the sender still gets through. ntfy.sh caps attachments at
15 MB. The admin page's Send section also accepts an uploaded
photo from the local network.

**iPhone senders:** the iOS ntfy app is receive-first. Its ⋯ menu
offers only "Send test notification" — a canned message, with no
way to type your own text or set the title. For real messages, open
the topic in Safari instead: `https://ntfy.sh/<your-topic>` has a
message box and a Title field, and Share → Add to Home Screen makes
it feel like an app. The iOS app still delivers notifications
normally; this was verified live with an iPhone sender on the bench
build (her test notification reached the TV; her real messages go
through Safari).

Two things to warn senders about: subscribing means their phone
also gets a notification whenever anyone sends to the TV, and the
topic name is a password — do not forward it around.

**Replies (optional):** if the TV's owner should be able to message
a phone back, create a *second* random topic the same way, subscribe
the recipients' phones to it, and install ntfy on the owner's phone
subscribed to just that topic. The Pi never subscribes to it, so her
messages go to phones only and never appear on her own TV.

**Word filter (v0.7.5):** message text and photo captions are
checked against a built-in bad-word list on their way to the
screen, and any hit is replaced with stars of the same length.
Matching is whole-word, so "hello" and "class" pass untouched.
It is a net for slips, not a censor — deliberate disguises
(f*ck, l33t) get through. The admin page's ntfy section can
turn it off and add your own words (comma separated); changes
apply to the next message, no restart needed.

## 10. Resilience (already installed — verify it)

`install.sh` ran `resilience.sh` at the end. After your reboot from
step 3, verify the watchdog is armed:

```bash
systemctl show -p RuntimeWatchdogUSec
```

It should print `RuntimeWatchdogUSec=14s`. The health timer shows
under `systemctl --user list-timers tvmsg-health.timer`. If you ever
need to redo this layer (new card, fresh image), just run
`bash ~/tv-messenger/resilience.sh` and reboot.

## 11. Deploy checklist (at the viewer's home)

- [ ] CEC enabled in her TV's settings
- [ ] Pi on a free input, wall power (not TV USB)
- [ ] Physical addresses set for *her* inputs (they may differ from
      your bench)
- [ ] Return-method ladder run on *her* TV; winner saved
- [ ] Chime picked with her in the room, at her real volume
- [ ] Display mode chosen for her habits
- [ ] A message sent from your phone, from somewhere else in the
      house — full cycle watched once
- [ ] A message sent after you have left (the real test)
- [ ] Her phone set up on the reply topic, if you use one
- [ ] Topic shared with the other senders, privately
- [ ] Tailscale installed and signed in, and the admin page opened
      from your phone with Wi-Fi off, before you leave (section 12)

Nothing about the viewer's routine changes: her remote, her stick,
and her input all stay exactly as they were. The Pi only borrows
the screen.

## 12. Remote access from anywhere: Tailscale

The admin page is LAN-only on purpose — it has no login, so it must
never face the open internet. If the box lives somewhere you do
not, that leaves you unable to change settings or press Update now
without a trip. The fix is Tailscale: it puts the Pi on your own
private encrypted network (a "tailnet"), reachable only from your
devices, with no ports opened on the viewer's router.

Do this **while you are on-site** — enrolling the Pi is easiest
standing next to it:

```bash
curl -fsSL https://tailscale.com/install.sh | sh
sudo tailscale up
```

`tailscale up` prints a sign-in link. Open it on your phone, sign
in with your Tailscale account, and approve the machine. Then find
the Pi's tailnet address:

```bash
tailscale ip -4
```

It will be a `100.x` address, and with MagicDNS the Pi is also
reachable by name (something like `tvmsg.your-tailnet.ts.net`).

**Test before you leave:** turn your phone's Wi-Fi **off** (so it
is on cellular, truly remote) and open
`http://<the 100.x address>:8080/admin`. The admin page should
load. SSH works the same way from anywhere:
`ssh tvmsg@<the 100.x address>`.

Notes:

- The free personal tier is plenty for this. The Pi stays signed in
  across reboots and updates.
- Tailscale is now the security boundary for the admin page — keep
  your Tailscale account login strong (a passkey or two-factor).
- If the box ever changes owners, remove it from your tailnet in
  the Tailscale admin console first.

## 13. Maintenance

- **Updates:** the admin System section flags new versions; press
  **Update now**. The box pulls the code and restarts itself.
- **Finding the box:** it serves a Project Finder fingerprint at
  `/api/status`, the idle screen shows its admin address, and
  the admin page header shows the Pi's IP address. If Project
  Finder does not list it, check Wi-Fi power saving:
  `iwconfig wlan0` saying `Power Management:on` means the radio
  can sleep through the finder's first probe. Turn it off for
  good with `sudo nmcli connection modify preconfigured
  802-11-wireless.powersave 2` (use your connection's name if
  it differs) and for right now with
  `sudo iwconfig wlan0 power off`.
- **Shut down:** System → **Shut down the Pi** powers the box
  off completely; bring it back by switching its power off and
  on. On a box installed before v0.7.2 the button first shows a
  one-time permission fix (two lines to run in a terminal —
  the same grant install.sh now sets up alongside reboot).
- **Logs if something is off:** `sudo journalctl _SYSTEMD_USER_UNIT=tvmsg.service`
  over SSH.

## 14. Troubleshooting (bench-learned)

| Symptom | Likely cause and fix |
|---|---|
| No chime at all | Sound is going to the headphone jack. The installer writes `~/.asoundrc` to the HDMI card — check it exists. Do not add a Chromium `--alsa-output-device` flag; on the bench it silenced the chime completely. |
| Emojis show as empty boxes or outlines | Install the color emoji font: `sudo apt install -y fonts-noto-color-emoji`, then resend (no reboot needed). |
| TV takes the message but never returns | Wrong return method for this TV — run the ladder (step 6). Also possible: the home source fell asleep during a long hold; the wake poke in the return path handles it, so test with a long hold, not just a short one. |
| Return works but takes ~10 seconds | Old behavior — update. Current code batches the return frames into one CEC session. |
| A message sent during an update/restart never appeared | It was published while the service was down. Current code replays the last 2 minutes on reconnect; resend if it was older. |
| Message text renders tiny | Fixed in v0.4.1 (the auto-fit measured the wrong element). Update. |
| Kiosk screen is black / service crash-loops after install | The seat group change needs the one reboot from step 3. |
| `git clone` fails on a fresh Lite image | git is not in Lite — `sudo apt install -y git` first (step 3). |
| TV will not wake for a message | CEC is off in the TV settings (step 4), or the Pi is on TV USB power that sleeps with the TV (step 1). |
| Sender's messages all say the default name | The ntfy **Title** field was left blank — the name comes from the title (step 9). |
| Button press does nothing / admin says button not active | GPIO permission or wiring — see step 16 (gpio group; button to GPIO 17 and ground, 10k pull-up to 3.3V; relay in momentary mode). |

## 15. Optional: moving the box to a new home

The box joins the Wi-Fi it was set up on. To move it to a different
network without a keyboard, a rehoming tool such as Comitup (a
captive-portal join flow) can be installed alongside; it is a
separate step and not required for a fixed installation. At minimum,
before unplugging at the old place, note the admin address — after
the move, the idle screen and Project Finder are how you find it on
the new network.

## 16. Optional: the ack button (v0.7.0)

A big button on the case lets the viewer say "I saw it." One press
while a message is showing (or between its repeats) ends the
showing early: the TV first shows a big green "Got it!" for a
few seconds, so she can see the press took, then hands the TV
back, and posts an ack to the family's
phones — "Mom saw Mark's message: ..." — over the second ntfy
topic (the Mom-to-family one from step 9).

**Wiring** (the button is a plain contact closure to ground):

- Button, normally-open contacts: GPIO 17 (physical pin 11) and
  ground (physical pin 9 — any ground pin works).
- A 10k resistor from GPIO 17 to 3.3V (physical pin 1) as the
  pull-up. (The software also asks for the internal pull-up, but
  the resistor is the one that always works.)
- Optional remote: a 5 V remote-control relay receiver, set to
  **momentary (jog) mode**, with its normally-open contacts wired
  across the same two points as the button — COM to ground, NO to
  GPIO 17. A fob press is then exactly a button press. Power the
  receiver from the Pi's 5V (physical pin 2) and ground, or its
  own USB supply. The contacts must be dry — no voltage from the
  relay side ever reaches the GPIO.

**Setup:** admin page → **Phone sending (ntfy)** → set **Ack
topic** to the Mom-to-family topic, leave Button GPIO at 17 and
the button enabled, Save, then restart the service (Update now,
or reboot). That section also reports whether the button is
being watched and the time of the last ack.

**Bench test:** send yourself a message, wait for it to appear,
press the button. A big green "Got it!" should come up for a
few seconds, then the TV should hand back,
the remaining repeats should not happen, and the ack should land
on your phone. Pressing the button with nothing showing does
nothing, on purpose.

If the admin page says the button is not active, check the
service log (`sudo journalctl _SYSTEMD_USER_UNIT=tvmsg.service`
— Pi OS keeps one shared journal, so `journalctl --user` finds
nothing). The button line names the fix: a persistent
Errno 13 is GPIO permission — add the service user to the
gpio group (`sudo usermod -aG gpio tvmsg`, then reboot).
(An Errno 13 that only happens at boot was the udev
handover race; 0.7.4 retries through it.) Errno 22 on a
version before 0.7.3 was the kernel's renumbered GPIO
interface; 0.7.3 translates the pin number, so update first.
