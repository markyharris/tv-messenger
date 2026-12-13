#!/usr/bin/env python3
"""TV Messenger - put Mark's messages on Brenda's TV.

A message arrives (ntfy push, local API, or the admin page). The service
uses HDMI-CEC to switch the TV to this Pi's input, shows the message
full-screen via the kiosk page, holds it, optionally repeats it, then
routes the TV back to the home input (the Roku). If the Pi woke the TV,
it can put it back to sleep afterwards.

CEC facts proven on the bench (Nov 27-28, 2026, Vizio test TV):
  - `standby 0` powers the TV off; `on 0` powers it on, landing on the
    home/last input (NOT on the Pi) - so a takeover needs the `as` step.
  - `as` (Active Source) switches the TV to the Pi.
  - Set Stream Path and Inactive Source were IGNORED by the Vizio.
    Return home works via a Routing Change broadcast (opcode 0x80):
    tx 1F:80:<pi phys>:<home phys>
  - The return is state-dependent: a home source asleep after the hold
    may be refused, so the Pi pokes it awake (Play keypress) first.
  - The full TV-off path is verified end to end: wake from standby,
    show (with repeats), return, and back to standby.

The return method is per-TV config (`return_method`), because TVs
differ in which command they obey. The admin page's TV Setup section
offers the methods as a ranked test ladder so a new TV can be set up
from a browser, with no SSH.

Set TVMSG_CEC_DRYRUN=1 to log CEC commands instead of executing them
(bench debugging and off-device testing).
"""

import errno
import glob
import io
import json
import math
import os
import re
import socket
import struct
import subprocess
import threading
import time
import urllib.request
import urllib.error
import wave
from datetime import datetime

from flask import (Flask, Response, jsonify, redirect, render_template_string,
                   request)

VERSION = "0.7.10"
BASE = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.environ.get("TVMSG_CONFIG", os.path.join(BASE, "config.json"))
DRYRUN = os.environ.get("TVMSG_CEC_DRYRUN") == "1"
PORT = int(os.environ.get("TVMSG_PORT", "8080"))
REPO_RAW = ("https://raw.githubusercontent.com/markyharris/"
            "tv-messenger/main/tvmsg.py")
# ntfy.sh caps attachments at 15 MB. The Pi only ever holds one
# photo - the current one - in memory.
MAX_PHOTO_BYTES = 15 * 1024 * 1024

DEFAULTS = {
    "pi_phys": "2.0.0.0",        # this Pi's HDMI physical address (HDMI 2)
    "home_phys": "1.0.0.0",      # home source physical address (HDMI 1, Roku)
    "display_mode": "repeat",    # repeat | repeat_if_off | stay
    "hold_minutes": 3.0,         # how long a message stays on screen
    "repeats": 2,                # extra showings after the first (0 = once)
    "repeat_gap_minutes": 10.0,  # gap between showings
    "stay_minutes": 30.0,        # stay mode: restore after this long
    "bg_style": "black",         # key into BG_PRESETS
    "wake_tv": True,             # power the TV on if it is off
    "return_to_standby": True,   # if we woke the TV, put it back to sleep
    "chime": True,               # play the chime when a message appears
    "chime_preset": "current",   # key into CHIME_PRESETS
    "chime_volume": 0.9,         # 0.1 .. 1.0
    "chime_scale": 1.0,          # note length multiplier 0.6 .. 1.8
    "home_logical": 4,           # home source CEC logical address (playback 1)
    "wake_home_on_return": True,  # poke home source awake before routing back
    "return_method": "routing_change",  # key into RETURN_METHODS
    "ntfy_topic": "",            # private ntfy topic; empty disables ntfy
    "ntfy_server": "https://ntfy.sh",
    "ack_topic": "",             # topic the ack button reports to
                                 # (Mom -> Mark); empty disables acks
    "button_gpio": 17,           # BCM pin of the ack/dismiss button
    "button_enabled": True,      # watch the button at all
    "filter_on": True,           # star out bad words in shown text
    "filter_extra": "",          # extra words to star, comma separated
    "default_sender": "Mark",
    "tv_warmup_seconds": 4,      # delay after power-on before switching
}

# Ranked by how likely a TV is to obey each one; the admin page offers
# them in this order as test buttons, and the winner is saved per TV.
RETURN_METHODS = [
    ("routing_change", "Routing Change broadcast"),
    ("stream_path", "Set Stream Path"),
    ("stream_path_wake", "Wake source, then Set Stream Path"),
    ("inactive_source", "Inactive Source"),
]
RETURN_METHOD_KEYS = [k for k, _ in RETURN_METHODS]


def load_config():
    cfg = dict(DEFAULTS)
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH) as f:
                cfg.update(json.load(f))
        except (OSError, ValueError) as e:
            print(f"config load failed, using defaults: {e}", flush=True)
    return cfg


def save_config():
    try:
        with open(CONFIG_PATH, "w") as f:
            json.dump(CFG, f, indent=1, sort_keys=True)
    except OSError as e:
        print(f"config save failed: {e}", flush=True)


CFG = load_config()


def phys_bytes(phys):
    """'2.0.0.0' -> (0x20, 0x00)"""
    p = [int(x) for x in phys.split(".")]
    return (p[0] << 4) | p[1], (p[2] << 4) | p[3]


def sniff_image(data):
    """MIME type for the image formats the kiosk's Chromium can
    show, judged by magic bytes: a sender's declared type can lie,
    and some phones produce formats a browser cannot display at
    all (HEIC). Returns None for anything else."""
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def parse_scan(out):
    """Parse `cec-client` scan output into a list of device dicts."""
    devices = []
    cur = None
    for line in (out or "").splitlines():
        m = re.match(r"device #(\d+):\s*(.*)", line.strip())
        if m:
            cur = {"num": m.group(1), "name": m.group(2).strip(),
                   "phys": "", "vendor": "", "osd": "", "power": ""}
            devices.append(cur)
            continue
        if cur is None:
            continue
        m = re.match(r"(address|vendor|osd string|power status):\s*(.*)",
                     line.strip())
        if m:
            key = {"address": "phys", "osd string": "osd",
                   "power status": "power"}.get(m.group(1), m.group(1))
            cur[key] = m.group(2).strip()
    return devices


class Cec:
    """Thin wrapper over cec-client, one-shot mode (proven on the bench)."""

    def _run(self, cmds, timeout=30):
        for cmd in cmds:
            print(f"CEC >> {cmd}" + (" (dryrun)" if DRYRUN else ""),
                  flush=True)
        if DRYRUN:
            return ""
        try:
            r = subprocess.run(
                ["cec-client", "-s", "-d", "1"],
                input="\n".join(cmds) + "\n",
                capture_output=True, text=True, timeout=timeout,
            )
            return r.stdout or ""
        except (OSError, subprocess.TimeoutExpired) as e:
            print(f"CEC send failed: {e}", flush=True)
            return ""

    def _send(self, cmd, timeout=30):
        return self._run([cmd], timeout=timeout)

    def _send_many(self, cmds):
        """Several frames in ONE cec-client session: each separate
        invocation pays seconds of adapter startup, and three of them
        in a row made the return lag ~10 s behind the screen change."""
        if cmds:
            self._run(cmds)

    def power_status(self):
        out = self._send("pow 0")
        if "power status: on" in out:
            return "on"
        if "standby" in out:
            return "standby"
        return "on" if DRYRUN else "unknown"

    def power_on(self):
        self._send("on 0")

    def standby(self):
        self._send("standby 0")

    def take_screen(self):
        self._send("as")

    def scan(self):
        return parse_scan(self._send("scan", timeout=60))

    def wake_frames(self):
        """Poke the home source awake with a Play keypress. A source
        that fell asleep during the hold may be refused by the TV when
        we try to route back to it (seen on the bench: the return
        failed after a 3-minute hold with a sleeping Fire TV, and
        worked when it was awake)."""
        la = int(CFG.get("home_logical", 4))
        return [f"tx 1{la:X}:44:44",   # User Control Pressed: Play
                f"tx 1{la:X}:45"]      # User Control Released

    def return_frames(self, method=None):
        a, b = phys_bytes(CFG["pi_phys"])
        c, d = phys_bytes(CFG["home_phys"])
        m = method or CFG.get("return_method", "routing_change")
        if m == "stream_path":
            return [f"tx 1F:86:{c:02X}:{d:02X}"]
        if m == "stream_path_wake":
            return self.wake_frames() + [f"tx 1F:86:{c:02X}:{d:02X}"]
        if m == "inactive_source":
            return [f"tx 10:9D:{a:02X}:{b:02X}"]
        return [f"tx 1F:80:{a:02X}:{b:02X}:{c:02X}:{d:02X}"]

    def return_home(self, method=None):
        m = method or CFG.get("return_method", "routing_change")
        if CFG.get("wake_home_on_return", True) and m != "stream_path_wake":
            self._send_many(self.wake_frames())
            time.sleep(0.8)
        self._send_many(self.return_frames(m))

    def home_is_active(self):
        """Ask the bus who is showing (Request Active Source, 0x85).

        True only on a positive Active Source reply carrying the home
        address; silence proves nothing (the home source may be asleep
        or not CEC-responsive), so callers treat False as 'carry on'.
        Best-effort by design - if it never fires, behavior degrades
        to always restoring, never to leaving a message up forever."""
        c, d = phys_bytes(CFG["home_phys"])
        print("CEC >> tx 1F:85 (who is active?)"
              + (" (dryrun)" if DRYRUN else ""), flush=True)
        if DRYRUN:
            return False
        try:
            p = subprocess.Popen(
                ["cec-client", "-s", "-d", "8"],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, text=True)
            try:
                out, _ = p.communicate("tx 1F:85\n", timeout=4)
            except subprocess.TimeoutExpired:
                p.kill()
                out, _ = p.communicate()
        except OSError as e:
            print(f"CEC active-source probe failed: {e}", flush=True)
            return False
        return f":82:{c:02X}:{d:02X}" in (out or "")


CEC = Cec()


# Seconds the "Got it!" feedback frame stays up after an ack press
# (v0.7.1) - long enough for two display-page polls (1.5 s apart)
# and for her to see it before the TV goes back to her program.
ACK_FEEDBACK_SECONDS = 3.5


# Words starred out of shown text (v0.7.5): message bodies and
# photo captions pass through censor_text() on their way to the
# screen. Matching is whole-word (so "hello", "class" and
# "peacock" are safe) with a small set of suffixes, so one stem
# covers fuck/fucks/fucked/fucking/fucker. Deliberate disguises
# (f*ck, l33t) are NOT caught - this is a net for slips by
# family senders, not a censor for determined ones. The admin
# page can add words (filter_extra) and turn the filter off.
_BAD_WORDS = frozenset("""
arse arsehole ass asshole bastard bitch blowjob bollocks boner
boob bugger bullshit clit cock crap cunt damn dick dildo douche
douchebag dyke fag faggot fuck goddamn hell homo jackass jerkoff
jizz knob labia motherfucker muff nigger nigga piss porn prick
pube pussy retard scrotum shit slut smegma snatch spunk tit
tosser turd twat wank wanker whore
""".split())
_CENSOR_SUFFIX = r"(?:s|es|ed|ing|er|ers)?"
_censor_cache = {}


def _censor_re(extra):
    words = set(_BAD_WORDS)
    for w in re.split(r"[,\s]+", (extra or "").lower()):
        if w:
            words.add(w)
    stems = "|".join(sorted((re.escape(w) for w in words),
                            key=len, reverse=True))
    return re.compile(r"\b(?:" + stems + r")" + _CENSOR_SUFFIX
                      + r"\b", re.IGNORECASE)


def censor_text(text, extra=""):
    """Return `text` with each bad word replaced by stars of the
    same length. Clean text comes back unchanged."""
    if not text:
        return text
    rx = _censor_cache.get(extra)
    if rx is None:
        rx = _censor_re(extra)
        _censor_cache.clear()
        _censor_cache[extra] = rx
    return rx.sub(lambda m: "*" * len(m.group(0)), text)


class Messenger:
    """Owns the display cycle: takeover -> hold -> (gap -> show)* -> return."""

    def __init__(self):
        self.lock = threading.Lock()
        self.current = None      # dict(kind, text, sender, received, showing)
        self._cycle_thread = None
        self._dismiss = threading.Event()  # ack button ends the cycle
        self.feedback_until = 0.0  # ack feedback frame deadline
        self.last_ack = ""       # time of the last button ack
        self.chime_nonce = 0
        self.chime_override = None  # dict(preset, volume, scale) or None
        self.stay_deadline = None   # epoch float while a stay runs
        self.photo_data = None      # bytes of the current photo
        self.photo_mime = ""        # its sniffed MIME type
        self.photo_seq = 0          # bumped per photo; the page keys on it

    def _install(self, current):
        """Make `current` what the screen shows, starting the display
        cycle if none is running. A running cycle picks the new
        content up at its next showing - or, in stay mode, right
        away on screen, with the stay timer restarted."""
        if CFG.get("filter_on", True) and current.get("text"):
            clean = censor_text(current["text"],
                                CFG.get("filter_extra", ""))
            if clean != current["text"]:
                print("filter: starred bad word(s) in a "
                      + current.get("kind", "message"), flush=True)
                current = dict(current, text=clean)
        with self.lock:
            current["showing"] = bool(self.current
                                      and self.current["showing"])
            self.current = current
            # New content cancels a pending dismiss: she has not
            # seen this one yet. (Without this, a press during the
            # repeat gap would end the cycle and the finally block
            # would throw the new message away unseen.)
            self._dismiss.clear()
            if self._cycle_thread and self._cycle_thread.is_alive():
                if CFG.get("display_mode") == "stay":
                    self.stay_deadline = (time.time()
                                          + float(CFG["stay_minutes"]) * 60)
                return True
            self._cycle_thread = threading.Thread(target=self._cycle,
                                                  daemon=True)
            self._cycle_thread.start()
            return True

    def show_message(self, text, sender):
        text = (text or "").strip()
        if not text:
            return False
        return self._install({
            "kind": "text",
            "text": text,
            "sender": sender or CFG["default_sender"],
            "received": datetime.now().strftime("%I:%M %p"),
        })

    def show_photo(self, data, caption, sender):
        """Show a photo full-screen, with the sender name and the
        caption along the bottom. The caption rides in the text
        slot, so the cycle and the chime treat a photo exactly like
        a text message. The bytes stay out of `current` (that dict
        is JSON-serialized for /state); the display page fetches
        them from /photo, keyed by the sequence number."""
        if not data or len(data) > MAX_PHOTO_BYTES:
            return False
        mime = sniff_image(data)
        if not mime:
            return False
        with self.lock:
            self.photo_seq += 1
            self.photo_data = data
            self.photo_mime = mime
            seq = self.photo_seq
        return self._install({
            "kind": "photo",
            "text": (caption or "").strip(),
            "sender": sender or CFG["default_sender"],
            "received": datetime.now().strftime("%I:%M %p"),
            "photo": seq,
        })

    def current_photo(self):
        with self.lock:
            return self.photo_data, self.photo_mime

    def test_chime(self, preset=None, volume=None, scale=None):
        """Ask the kiosk page to play a chime now (admin audition)."""
        with self.lock:
            self.chime_nonce += 1
            self.chime_override = {"preset": preset, "volume": volume,
                                   "scale": scale}

    def _set_showing(self, flag):
        with self.lock:
            if self.current:
                self.current["showing"] = flag

    def dismiss(self):
        """End the current cycle early (the ack button). Returns a
        copy of the message that was on the cycle, or None when
        nothing is up - a press with nothing showing is ignored.
        The cycle thread notices the event within moments, runs
        its normal return-home step, and skips any remaining
        showings."""
        with self.lock:
            if not self.current:
                return None
            cur = dict(self.current)
        self._dismiss.set()
        return cur

    def note_ack(self):
        with self.lock:
            self.last_ack = datetime.now().strftime("%I:%M %p")

    def _begin_feedback(self):
        """Put the "Got it!" frame up (the display page keys on
        state()["feedback"]) for ACK_FEEDBACK_SECONDS."""
        with self.lock:
            self.feedback_until = time.time() + ACK_FEEDBACK_SECONDS

    def _end_feedback(self):
        with self.lock:
            self.feedback_until = 0.0

    def _cycle(self):
        woke_tv = False
        quiet = False  # stay mode: she is back home; leave the TV alone
        try:
            if CEC.power_status() != "on":
                if not CFG["wake_tv"]:
                    return
                CEC.power_on()
                woke_tv = True
                time.sleep(float(CFG["tv_warmup_seconds"]))
            mode = CFG.get("display_mode", "repeat")
            if mode == "stay":
                quiet = self._stay_once()
            else:
                showings = 1 + max(0, int(CFG["repeats"]))
                if mode == "repeat_if_off" and not woke_tv:
                    # The TV was already on: she is probably right
                    # there watching, so one showing is enough.
                    showings = 1
                for i in range(showings):
                    if i > 0:
                        # Gap between showings; a dismiss here
                        # cancels the remaining showings.
                        if self._dismiss.wait(
                                float(CFG["repeat_gap_minutes"]) * 60):
                            break
                    CEC.take_screen()
                    self._set_showing(True)
                    # Hold; a dismiss cuts it short and the normal
                    # return below still runs.
                    self._dismiss.wait(float(CFG["hold_minutes"]) * 60)
                    dismissed = self._dismiss.is_set()
                    if dismissed:
                        # v0.7.1: show the "Got it!" frame before
                        # handing the TV back, so she can see the
                        # press took.
                        self._begin_feedback()
                    self._set_showing(False)
                    if dismissed:
                        time.sleep(ACK_FEEDBACK_SECONDS)
                        self._end_feedback()
                    CEC.return_home()
                    if self._dismiss.is_set():
                        break
        finally:
            with self.lock:
                self.current = None
                self.stay_deadline = None
            if woke_tv and CFG["return_to_standby"] and not quiet:
                CEC.standby()

    def _stay_once(self):
        """Stay mode: one showing that remains until she switches
        back herself or the stay timer expires. Returns True when the
        home source is positively back on screen at expiry (someone
        took the TV back) - the caller then skips the standby too."""
        CEC.take_screen()
        self._set_showing(True)
        with self.lock:
            self.stay_deadline = (time.time()
                                  + float(CFG["stay_minutes"]) * 60)
        while True:
            if self._dismiss.is_set():
                break
            with self.lock:
                deadline = self.stay_deadline or 0
            remaining = deadline - time.time()
            if remaining <= 0:
                break
            self._dismiss.wait(min(5.0, remaining))
        dismissed = self._dismiss.is_set()
        if dismissed:
            self._begin_feedback()
        self._set_showing(False)
        if CEC.home_is_active():
            self._end_feedback()
            return True
        if dismissed:
            time.sleep(ACK_FEEDBACK_SECONDS)
            self._end_feedback()
        CEC.return_home()
        return False

    def state(self):
        with self.lock:
            base = dict(self.current) if self.current else {}
            base.setdefault("showing", False)
            base["chime_nonce"] = self.chime_nonce
            base["chime_override"] = self.chime_override
            base["last_ack"] = self.last_ack
            base["feedback"] = time.time() < self.feedback_until
            return base


MSG = Messenger()

# --- The ack button (v0.7.0) -------------------------------------
# One big button on the case (and, wired in parallel across the
# same two points, a remote-control relay's normally-open contacts,
# so a fob press from her chair is the same signal). One press
# while a message is on its cycle means "I saw it": the cycle ends
# early - the TV goes back to her program - and an ack is published
# to the ack topic for the family to see. A press with nothing
# showing is ignored. The button is strictly an add-on: any failure
# (no GPIO, no permission, no library) disables it and leaves the
# rest of the app exactly as it was. Stdlib only, via sysfs GPIO -
# the self-updater cannot install new packages.

BUTTON = {"active": False}


def publish_ack(text):
    """POST one ack to the ack topic. Returns True on success."""
    topic = (CFG.get("ack_topic") or "").strip()
    if not topic:
        print("button: ack skipped - no ack topic configured",
              flush=True)
        return False
    url = CFG["ntfy_server"].rstrip("/") + "/" + topic
    req = urllib.request.Request(
        url, data=text.encode("utf-8"), method="POST",
        headers={"Title": "TV Messenger - Mom"})
    try:
        with urllib.request.urlopen(req, timeout=10):
            pass
    except Exception as e:
        print(f"button: ack publish failed: {e}", flush=True)
        return False
    print(f"button: ack published: {text}", flush=True)
    return True


def ack_text_for(cur):
    sender = cur.get("sender") or "someone"
    snippet = " ".join((cur.get("text") or "").split())[:80]
    if cur.get("kind") == "photo":
        base = f"Mom saw the photo from {sender}"
        return base + (f': "{snippet}"' if snippet else "")
    return f"Mom saw {sender}'s message: \"{snippet}\""


def on_button_press():
    """One press: dismiss what's showing and report the ack.
    The dismiss is set first so the TV starts back at once; the
    ack publish (a network call) happens on its own thread."""
    cur = MSG.dismiss()
    if cur is None:
        print("button: pressed with nothing showing - ignored",
              flush=True)
        return False
    MSG.note_ack()
    threading.Thread(target=publish_ack, args=(ack_text_for(cur),),
                     daemon=True).start()
    return True


class ButtonWatcher:
    """Debounced, edge-triggered watch on an active-low input.
    level_fn() returns the raw pin level (0 = pressed). A press
    fires once, only after the level has been stable for `stable`
    reads, and not again until a stable release - so a held
    button, contact bounce, or a relay left in toggle mode can
    never ack twice. level_fn is injectable for tests."""

    def __init__(self, level_fn, on_press, interval=0.05, stable=3):
        self.level_fn = level_fn
        self.on_press = on_press
        self.interval = interval
        self.stable = stable
        self._stop = threading.Event()

    def stop(self):
        self._stop.set()

    def run(self):
        stable_level = 1       # inputs idle high (pulled up)
        run_len = 0
        while not self._stop.is_set():
            try:
                level = self.level_fn()
            except OSError as e:
                print(f"button: read failed ({e}); watcher stopping",
                      flush=True)
                return
            if level == stable_level:
                run_len = 0
            else:
                run_len += 1
                if run_len >= self.stable:
                    stable_level = level
                    run_len = 0
                    if level == 0:
                        try:
                            self.on_press()
                        except Exception as e:
                            print(f"button: handler failed: {e}",
                                  flush=True)
            self._stop.wait(self.interval)


def _sysfs_number(pin, root="/sys/class/gpio"):
    """Translate a BCM pin number into the sysfs global number.

    Kernels since about 6.6 give the SoC gpiochip a nonzero base
    (512 on a Pi 3/4, more on a Pi 5), so BCM 17 is sysfs 529
    there and exporting the bare 17 fails with EINVAL; older
    kernels use base 0 and the numbers match. The SoC chip is
    the one whose label starts with "pinctrl-"; the board's
    other chips (firmware, expander) are not header pins. Falls
    back to the bare pin when no such chip is found."""
    try:
        for chip in sorted(glob.glob(root + "/gpiochip*")):
            with open(chip + "/label") as f:
                label = f.read().strip()
            if label.startswith("pinctrl-"):
                with open(chip + "/base") as f:
                    return int(f.read().strip()) + pin
    except (OSError, ValueError):
        pass
    return pin


SETUP_RETRY_SECONDS = 3.0


def _open_input(base):
    """Write direction=in and open the value file. At boot the
    pin's files can appear a moment before udev hands them to
    the gpio group, so a Permission denied here is retried for
    a few seconds before it is believed."""
    deadline = time.time() + SETUP_RETRY_SECONDS
    while True:
        try:
            with open(base + "/direction", "w") as f:
                f.write("in")
            return open(base + "/value", "rb", buffering=0)
        except OSError as e:
            if e.errno != errno.EACCES or time.time() >= deadline:
                raise
            time.sleep(0.1)


def _sysfs_level_fn(pin, root="/sys/class/gpio"):
    """Set up a sysfs GPIO input and return a level reader, or
    None when that is not possible. The wiring carries a hardware
    pull-up resistor; we also ask the firmware (pinctrl) to pull
    the pin up, as a bonus - its absence is not an error."""
    num = _sysfs_number(pin, root)
    base = f"{root}/gpio{num}"
    try:
        if not os.path.exists(base):
            with open(root + "/export", "w") as f:
                f.write(str(num))
            for _ in range(40):   # the new node appears
                if os.path.exists(base + "/value"):
                    break
                time.sleep(0.05)
        vf = _open_input(base)
    except OSError as e:
        if e.errno == errno.EACCES:
            fix = ("add the service user to the gpio group, "
                   "then restart the service")
        else:
            fix = ("check the pin is free - another driver or "
                   "an overlay may have claimed it")
        print(f"button: GPIO {pin} setup failed ({e}); button "
              f"disabled. Fix: {fix}.", flush=True)
        return None
    if num != pin:
        print(f"button: GPIO {pin} is sysfs {num} on this "
              "kernel", flush=True)
    try:
        subprocess.run(["pinctrl", "set", str(pin), "ip", "pu"],
                       capture_output=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        pass

    def read_level():
        vf.seek(0)
        return 1 if vf.read(1) == b"1" else 0

    return read_level


def button_loop():
    """Owns the button for the life of the process. Runs on its
    own thread; returning early just means no button."""
    if not CFG.get("button_enabled", True):
        print("button: disabled in config", flush=True)
        return
    try:
        pin = int(CFG.get("button_gpio", 17))
    except (TypeError, ValueError):
        pin = 17
    if not 2 <= pin <= 27:
        print(f"button: GPIO {pin} out of range; button disabled",
              flush=True)
        return
    fn = _sysfs_level_fn(pin)
    if fn is None:
        return
    BUTTON["active"] = True
    print(f"button: watching GPIO {pin} (ack + dismiss)", flush=True)
    ButtonWatcher(fn, on_button_press).run()


def ntfy_loop():
    topic = CFG["ntfy_topic"].strip()
    if not topic:
        print("ntfy disabled (no topic configured)", flush=True)
        return
    print(f"ntfy subscribing: {CFG['ntfy_server']}/{topic}", flush=True)
    seen_ids = []          # message ids already handled (replay dedupe)
    backoff = 5
    while True:
        # Ask ntfy to replay anything published in the last two minutes
        # on every (re)connect: without `since`, a message sent while
        # the service was restarting or the network was down is gone
        # for good (seen on the bench Nov 28, 2026 - two sends during
        # an Update-now restart never arrived). Replays are filtered
        # by message id, and anything older than 10 minutes is dropped,
        # so a restart never re-shows an old message.
        since = int(time.time()) - 120
        url = (f"{CFG['ntfy_server'].rstrip('/')}/{topic}/json"
               f"?since={since}")
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "tvmsg"})
            with urllib.request.urlopen(req, timeout=120) as resp:
                backoff = 5
                for raw in resp:
                    line = raw.decode("utf-8", "replace").strip()
                    if not line:
                        continue
                    try:
                        evt = json.loads(line)
                    except ValueError:
                        continue
                    if evt.get("event") != "message":
                        continue
                    mid = evt.get("id")
                    if mid and mid in seen_ids:
                        continue
                    if mid:
                        seen_ids.append(mid)
                        del seen_ids[:-200]
                    if time.time() - float(evt.get("time") or 0) > 600:
                        continue
                    handle_ntfy_event(evt)
        except (urllib.error.URLError, OSError, TimeoutError) as e:
            print(f"ntfy connection lost ({e}); retry in {backoff}s",
                  flush=True)
            time.sleep(backoff)
            backoff = min(backoff * 2, 300)


def download_attachment(url):
    """Fetch an ntfy attachment. Its URL expires, so this runs the
    moment the event arrives. Returns the bytes, or None on any
    failure (including over the size cap)."""
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "tvmsg"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = resp.read(MAX_PHOTO_BYTES + 1)
    except (urllib.error.URLError, OSError, TimeoutError) as e:
        print(f"ntfy attachment download failed: {e}", flush=True)
        return None
    if len(data) > MAX_PHOTO_BYTES:
        print("ntfy attachment over the size cap; skipped", flush=True)
        return None
    return data


def handle_ntfy_event(evt):
    """Show one ntfy message event. A photo attachment wins: the
    picture goes full-screen and the message body becomes its
    caption (unless the body is just the file name, which some
    clients send when there is no caption). Anything that cannot
    be downloaded or is not a displayable image falls back to the
    plain text path, so the sender still gets through."""
    sender = evt.get("title") or None
    body = evt.get("message", "") or ""
    att = evt.get("attachment") or {}
    url = att.get("url")
    declared = (att.get("type") or "").lower()
    if url and (not declared or declared.startswith("image/")):
        caption = "" if body == att.get("name") else body
        data = download_attachment(url)
        if data is not None and MSG.show_photo(data, caption, sender):
            return True
        if not caption:
            body = "A photo arrived, but this TV could not show it."
    return MSG.show_message(body, sender)


# Screen backgrounds: key -> (admin label, CSS background). Curated
# dark gradients only - the huge white message text has to stay
# readable on every one of them.
BG_PRESETS = {
    "black": ("Black", "#000"),
    "midnight": ("Midnight Blue",
                 "linear-gradient(160deg, #0b1e3a, #16407a)"),
    "plum": ("Deep Plum", "linear-gradient(160deg, #2a1032, #552266)"),
    "forest": ("Forest", "linear-gradient(160deg, #0d2b1d, #1a6640)"),
    "wine": ("Wine", "linear-gradient(160deg, #330d16, #701a2e)"),
    "slate": ("Slate", "linear-gradient(160deg, #1c2126, #414d59)"),
}


def bg_css():
    return BG_PRESETS.get(CFG.get("bg_style"), BG_PRESETS["black"])[1]


# Chime patterns: (frequency Hz, start s, duration s) at scale 1.0.
# Brenda is hard of hearing and age-related loss takes the high
# frequencies first, so the list leads with low, long patterns. The
# WAV is rendered from config (preset + volume + note-length scale)
# and played by the kiosk page with an <audio> element: the bench
# showed a WebAudio oscillator stayed silent in kiosk Chromium even
# with the autoplay flag, while an audio element works.
CHIME_PRESETS = {
    "deep_doorbell": ("Deep Doorbell - low, descending",
                      [(392.0, 0.0, 1.00), (330.0, 0.85, 1.60)]),
    "low_climb": ("Low Climb - 523 to 659, twice",
                  [(523.0, 0.0, 0.55), (659.0, 0.50, 0.90),
                   (523.0, 1.60, 0.55), (659.0, 2.10, 1.20)]),
    "current": ("Current - 784 to 988, twice",
                [(784.0, 0.0, 0.55), (988.0, 0.45, 0.85),
                 (784.0, 1.45, 0.55), (988.0, 1.90, 1.10)]),
    "bright": ("Bright - 988 to 1319, twice",
               [(988.0, 0.0, 0.50), (1319.0, 0.42, 0.85),
                (988.0, 1.42, 0.50), (1319.0, 1.84, 1.05)]),
    "triple_knock": ("Triple Knock - one low note, three strikes",
                     [(440.0, 0.0, 0.65), (440.0, 0.90, 0.65),
                      (440.0, 1.80, 1.10)]),
    "long_alert": ("Long Alert - alternating, about 4 seconds",
                   [(659.0, 0.0, 0.45), (880.0, 0.50, 0.45),
                    (659.0, 1.00, 0.45), (880.0, 1.50, 0.45),
                    (659.0, 2.00, 0.45), (880.0, 2.50, 1.00)]),
}

_chime_cache = {}


def render_chime(preset=None, volume=None, scale=None):
    preset = preset if preset in CHIME_PRESETS else CFG["chime_preset"]
    if preset not in CHIME_PRESETS:
        preset = "current"
    try:
        volume = float(CFG["chime_volume"] if volume is None else volume)
    except (TypeError, ValueError):
        volume = 0.9
    try:
        scale = float(CFG["chime_scale"] if scale is None else scale)
    except (TypeError, ValueError):
        scale = 1.0
    volume = min(1.0, max(0.05, volume))
    scale = min(2.5, max(0.4, scale))
    key = (preset, round(volume, 3), round(scale, 3))
    if key in _chime_cache:
        return _chime_cache[key]
    sr = 22050
    notes = [(f, s * scale, d * scale)
             for f, s, d in CHIME_PRESETS[preset][1]]
    total_s = max(s + d for _, s, d in notes) + 0.15
    gain = 0.55 * volume
    frames = bytearray()
    for i in range(int(sr * total_s)):
        t = i / sr
        v = 0.0
        for freq, start, dur in notes:
            lt = t - start
            if 0.0 <= lt < dur:
                env = min(1.0, lt / 0.03) * (1.0 - lt / dur) ** 0.8
                v += gain * env * math.sin(2.0 * math.pi * freq * lt)
        frames += struct.pack("<h", int(max(-1.0, min(1.0, v)) * 32767))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(bytes(frames))
    _chime_cache.clear()
    _chime_cache[key] = buf.getvalue()
    return _chime_cache[key]


def chime_src(preset=None, volume=None, scale=None):
    q = []
    if preset:
        q.append("p=" + str(preset))
    if volume is not None:
        q.append("v=" + str(volume))
    if scale is not None:
        q.append("s=" + str(scale))
    return "/chime.wav" + ("?" + "&".join(q) if q else "")


# ---------------------------------------------------------------- updates

UPDATE = {"available": False, "remote": None, "checked": None,
          "error": None}


def _vtuple(s):
    try:
        return tuple(int(x) for x in str(s).split("."))
    except ValueError:
        return (0,)


def lan_ip():
    """This Pi's LAN address, for the admin page and /api/status.
    UDP-connect trick: nothing is sent, the kernel just reports the
    source address it would use. '' when there is no route."""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
        finally:
            s.close()
    except OSError:
        return ""


_SSID_CACHE = {"ssid": "", "at": 0.0}


def wifi_ssid():
    """The SSID this Pi is currently joined to ('' when not on Wi-Fi).
    Asked of NetworkManager; cached 30 s because the display page
    polls /state every 1.5 s and this shells out."""
    now = time.time()
    if now - _SSID_CACHE["at"] < 30:
        return _SSID_CACHE["ssid"]
    ssid = ""
    try:
        out = subprocess.run(
            ["nmcli", "-t", "-f", "ACTIVE,SSID", "dev", "wifi"],
            capture_output=True, text=True, timeout=5).stdout
        for line in out.splitlines():
            if line.startswith("yes:"):
                ssid = line[4:].strip()
                break
    except Exception:
        ssid = ""
    _SSID_CACHE.update(ssid=ssid, at=now)
    return ssid


def check_update():
    try:
        req = urllib.request.Request(REPO_RAW,
                                     headers={"User-Agent": "tvmsg"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            text = resp.read().decode("utf-8", "replace")
        m = re.search(r'VERSION\s*=\s*"([0-9.]+)"', text)
        if not m:
            raise ValueError("no VERSION found in repo file")
        remote = m.group(1)
        UPDATE.update(remote=remote,
                      available=_vtuple(remote) > _vtuple(VERSION),
                      checked=datetime.now().strftime("%I:%M %p"),
                      error=None)
    except Exception as e:  # offline at Mom's is normal; stay quiet
        UPDATE.update(error=str(e)[:80],
                      checked=datetime.now().strftime("%I:%M %p"))
    return UPDATE


def update_loop():
    while True:
        check_update()
        time.sleep(6 * 3600)


ICON = ("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' "
        "viewBox='0 0 100 100'%3E%3Cpath d='M35 32 L50 12 L65 32' "
        "stroke='%23ffb02e' stroke-width='6' fill='none' "
        "stroke-linecap='round'/%3E%3Crect x='8' y='32' width='84' "
        "height='58' rx='9' fill='%23ffb02e'/%3E%3Crect x='21' y='45' "
        "width='58' height='32' rx='5' fill='%23111'/%3E%3Ccircle "
        "cx='38' cy='61' r='4.5' fill='%23fff'/%3E%3Ccircle cx='50' "
        "cy='61' r='4.5' fill='%23fff'/%3E%3Ccircle cx='62' cy='61' "
        "r='4.5' fill='%23fff'/%3E%3C/svg%3E")

DISPLAY_HTML = """<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>TV Messenger</title>
<link rel="icon" href="{{ icon }}">
<style>
  html,body{margin:0;height:100%;background:{{ bg }};color:#fff;
    font-family:Verdana,Arial,sans-serif;overflow:hidden}
  #idle{height:100%;display:flex;flex-direction:column;align-items:center;
    justify-content:center;color:#888}
  #clock{font-size:9vw;color:#bbb}
  #date{font-size:3vw;margin-top:1vh}
  #idle .note{font-size:2.2vw;margin-top:4vh}
  #idle .admin{font-size:1.8vw;margin-top:1.5vh;color:#666}
  #msg{height:100%;display:none;flex-direction:column;padding:4vh 5vw;
    box-sizing:border-box}
  #from{font-size:3.4vw;color:#ffb02e;margin-bottom:2.5vh;
    text-shadow:0 2px 10px rgba(0,0,0,.55)}
  #text{flex:1;min-height:0;overflow:hidden;display:flex;
    align-items:center}
  #textIn{width:100%;font-weight:bold;line-height:1.25;
    text-shadow:0 2px 12px rgba(0,0,0,.55)}
  #photoWrap{flex:1;min-height:0;display:none;flex-direction:column}
  #photoImg{flex:1;min-height:0;width:100%;object-fit:contain}
  #photoFrom{font-size:3.4vw;color:#ffb02e;margin-top:2vh;
    text-shadow:0 2px 10px rgba(0,0,0,.55)}
  #photoCaption{font-size:2.8vw;font-weight:bold;margin-top:1vh;
    text-shadow:0 2px 12px rgba(0,0,0,.55)}
  #when{font-size:2.2vw;color:#999;margin-top:2.5vh}
  #ack{height:100%;display:none;flex-direction:column;align-items:center;
    justify-content:center;text-align:center}
  #ackCheck{font-size:15vw;color:#57d977;line-height:1;
    text-shadow:0 2px 12px rgba(0,0,0,.55)}
  #ackText{font-size:9vw;font-weight:bold;margin-top:2vh;
    text-shadow:0 2px 12px rgba(0,0,0,.55)}
  #ackSub{font-size:3vw;color:#bbb;margin-top:2.5vh}
</style></head>
<body>
  <div id="idle">
    <div id="clock">--:--</div>
    <div id="date"></div>
    <div class="note">No new messages</div>
    <div class="admin" id="adminLine">Admin: http://tvmsg.local:8080/admin</div>
  </div>
  <div id="msg">
    <div id="from"></div>
    <div id="text"><div id="textIn"></div></div>
    <div id="photoWrap">
      <img id="photoImg" alt="">
      <div id="photoFrom"></div>
      <div id="photoCaption"></div>
    </div>
    <div id="when"></div>
  </div>
  <div id="ack">
    <div id="ackCheck">&#10003;</div>
    <div id="ackText">Got it!</div>
    <div id="ackSub">Your show is coming back</div>
  </div>
  <audio id="chimeEl" preload="auto"></audio>
<script>
var CHIME_ON = {{ 'true' if chime else 'false' }};
var lastReceived = "", lastChimeNonce = 0, lastBg = "", wasShowing = false,
    lastPhotoSeq = 0;
function fitText(){
  // Measure the inner block against the outer box. (Measuring the
  // flex container itself was the v0.4.0 bug: its scroll size lies
  // with a centered item, and the shrink loop bottomed out, leaving
  // tiny text.) Skip when the box has no real dimensions yet -
  // layout not settled - rather than trusting a zero reading.
  var box = document.getElementById('text'),
      el = document.getElementById('textIn');
  if(!box.clientHeight || !box.clientWidth) return;
  var size = 12; el.style.fontSize = size + "vw";
  while(size > 1.2 && (el.scrollHeight > box.clientHeight ||
                       el.scrollWidth > box.clientWidth)){
    size -= 0.5; el.style.fontSize = size + "vw";
  }
}
window.addEventListener('resize', function(){
  if(wasShowing) requestAnimationFrame(fitText);
});
function playSrc(src){
  var a = document.getElementById('chimeEl');
  try{
    a.src = src; a.load();
    var p = a.play();
    if(p && p.catch) p.catch(function(){});
  }catch(e){}
}
function tickClock(){
  var d = new Date();
  document.getElementById('clock').textContent = d.toLocaleTimeString(
    'en-US', {hour:'numeric', minute:'2-digit'});
  document.getElementById('date').textContent = d.toLocaleDateString(
    'en-US', {weekday:'long', month:'long', day:'numeric'});
}
setInterval(tickClock, 1000); tickClock();
function poll(){
  fetch('/state').then(function(r){return r.json()}).then(function(s){
    var idle = document.getElementById('idle'),
        msg = document.getElementById('msg'),
        ack = document.getElementById('ack');
    if(s.bg && s.bg !== lastBg){
      lastBg = s.bg;
      document.body.style.background = s.bg;
    }
    var al = document.getElementById('adminLine');
    if(al && s.ip){
      var at = 'Admin: http://' + s.ip + ':' + (s.port || 8080) +
               '/admin';
      if(s.ssid) at += '  ·  Wi-Fi: ' + s.ssid;
      if(al.textContent !== at) al.textContent = at;
    }
    if(CHIME_ON && s.chime_nonce && s.chime_nonce !== lastChimeNonce){
      lastChimeNonce = s.chime_nonce;
      var o = s.chime_override || {};
      playSrc('/chime.wav?p=' + encodeURIComponent(o.preset || '') +
              '&v=' + (o.volume == null ? '' : o.volume) +
              '&s=' + (o.scale == null ? '' : o.scale) +
              '&n=' + s.chime_nonce);
    }
    if(s.feedback){
      wasShowing = false;
      ack.style.display = 'flex'; msg.style.display = 'none';
      idle.style.display = 'none';
    } else if(s.showing){
      var needFit = !wasShowing; wasShowing = true;
      msg.style.display = 'flex'; idle.style.display = 'none';
      ack.style.display = 'none';
      var isPhoto = (s.kind === 'photo'),
          fromEl = document.getElementById('from'),
          textBox = document.getElementById('text'),
          wrap = document.getElementById('photoWrap');
      if(isPhoto){
        fromEl.style.display = 'none'; textBox.style.display = 'none';
        wrap.style.display = 'flex';
        if(s.photo !== lastPhotoSeq){
          lastPhotoSeq = s.photo;
          document.getElementById('photoImg').src =
            '/photo?n=' + s.photo;
        }
        document.getElementById('photoFrom').textContent =
          'Photo from ' + s.sender;
        var cap = document.getElementById('photoCaption');
        cap.textContent = s.text || '';
        cap.style.display = s.text ? 'block' : 'none';
      } else {
        fromEl.style.display = ''; textBox.style.display = '';
        wrap.style.display = 'none';
        fromEl.textContent = 'Message from ' + s.sender;
        var t = document.getElementById('textIn');
        if(t.textContent !== s.text){ t.textContent = s.text; needFit = true; }
        if(needFit) requestAnimationFrame(fitText);
      }
      document.getElementById('when').textContent = 'Received ' + s.received;
      var key = s.received + '|' + (isPhoto ? 'photo' + s.photo : s.text);
      if(lastReceived !== key){
        lastReceived = key;
        if(CHIME_ON) playSrc('/chime.wav?n=' +
                             encodeURIComponent(lastReceived));
      }
    } else {
      wasShowing = false;
      msg.style.display = 'none'; idle.style.display = 'flex';
      ack.style.display = 'none';
    }
  }).catch(function(){});
}
setInterval(poll, 1500); poll();
</script>
</body></html>"""

REFRESH_HTML = """<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>TV Messenger</title>
<link rel="icon" href="{{ icon }}">
<style>
  body{font-family:Verdana,Arial,sans-serif;background:#111;color:#ddd;
    display:flex;align-items:center;justify-content:center;height:100vh;
    margin:0;text-align:center}
</style></head>
<body>
  <div>
    <p style="font-size:1.3em">{{ msg }}</p>
    <p>Waiting for the service to answer again...</p>
  </div>
<script>
function check(){
  fetch('/health').then(function(r){
    if(r.ok){ setTimeout(function(){ location.replace('/admin#system'); },
                          1000); }
    else setTimeout(check, 2000);
  }).catch(function(){ setTimeout(check, 2000); });
}
setTimeout(check, 2500);
</script>
</body></html>"""

SHUTDOWN_HTML = """<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>TV Messenger</title>
<link rel="icon" href="{{ icon }}">
<style>
  body{font-family:Verdana,Arial,sans-serif;background:#111;color:#ddd;
    display:flex;align-items:center;justify-content:center;height:100vh;
    margin:0;text-align:center}
</style></head>
<body>
  <div>
    <p style="font-size:1.3em">Shutting down - the TV Messenger is
    turning off.</p>
    <p>To bring it back, switch the Pi's power off and on again.</p>
  </div>
</body></html>"""

SHUTDOWN_SETUP_HTML = """<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>TV Messenger</title>
<link rel="icon" href="{{ icon }}">
<style>
  body{font-family:Verdana,Arial,sans-serif;background:#111;color:#ddd;
    max-width:760px;margin:40px auto;padding:0 16px}
  pre{background:#000;padding:12px;border-radius:6px;overflow-x:auto;
    color:#7ee787}
  a{color:#3bc9db}
</style></head>
<body>
  <p style="font-size:1.2em">Shutdown needs a one-time setup first -
  the Pi is still on.</p>
  <p>The admin page has permission to reboot the Pi, but not to
  power it off. Run these two lines once in a terminal on the Pi
  (the same permission install.sh sets up on a fresh install),
  then press the button again:</p>
  <pre>echo "$(whoami) ALL=(root) NOPASSWD: /usr/bin/systemctl reboot, /usr/bin/systemctl poweroff" | sudo tee /etc/sudoers.d/tvmsg &gt;/dev/null
sudo chmod 440 /etc/sudoers.d/tvmsg</pre>
  <p><a href="/admin#system">Back to admin</a></p>
</body></html>"""


ADMIN_HTML = """<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>TV Messenger Admin</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<link rel="icon" href="{{ icon }}">
<style>
  body{font-family:Verdana,Arial,sans-serif;background:#141414;color:#eee;
    margin:0;padding:16px;max-width:760px;margin-left:auto;margin-right:auto}
  header{display:flex;align-items:center;gap:14px;margin-bottom:18px}
  header img{width:52px;height:52px}
  h1{font-size:1.45em;margin:0}
  .sub{color:#aaa;font-size:.9em;margin-top:3px}
  .warn{color:#ffb02e}
  section,details.sec{background:#1e1e1e;border-left:6px solid var(--a,#888);
    border-radius:8px;padding:14px 16px;margin-bottom:16px}
  h2{margin:0 0 10px 0;font-size:1.15em;color:var(--a)}
  h3{margin:18px 0 4px 0;font-size:1.02em;color:#eee;
    border-top:1px solid #333;padding-top:12px}
  details.sec summary{cursor:pointer;list-style:none}
  details.sec summary::-webkit-details-marker{display:none}
  details.sec summary h2{display:inline}
  details.sec summary::after{content:"\u25b8";float:right;color:var(--a,#888)}
  details.sec[open ] summary::after{content:"\u25be"}
  details.sec[open ] summary{margin-bottom:10px}
  label{display:block;margin:8px 0 3px 0;color:#ccc;font-size:.95em}
  input[type=text],input[type=number],input[type=file]{width:100%;
    box-sizing:border-box;
    padding:9px;font-size:1em;border-radius:6px;border:1px solid #444;
    background:#111;color:#eee}
  .row{display:flex;align-items:center;gap:10px;margin:9px 0}
  .row label{flex:0 0 150px;margin:0}
  .row input[type=range]{flex:1}
  .row output{flex:0 0 52px;text-align:right;font-weight:bold}
  .row .unit{color:#999;flex:0 0 34px}
  .check{display:flex;align-items:center;gap:9px;margin:9px 0}
  .check input{width:20px;height:20px}
  .check label{margin:0}
  button{background:var(--a);color:#111;border:0;border-radius:6px;
    padding:9px 16px;font-size:1em;font-weight:bold;cursor:pointer;
    margin:6px 6px 2px 0}
  button.plain{background:#333;color:#eee}
  .hint{color:#999;font-size:.88em;line-height:1.45}
  .preset{display:flex;align-items:center;gap:8px;margin:6px 0}
  .preset label{margin:0;flex:1}
  .preset input{width:19px;height:19px}
  table{border-collapse:collapse;width:100%;margin-top:8px;font-size:.92em}
  th,td{border-bottom:1px solid #333;padding:6px 8px;text-align:left}
  th{color:#aaa}
  .ladder{display:flex;align-items:center;gap:8px;margin:6px 0}
  .ladder label{margin:0;flex:1}
  .ladder input{width:19px;height:19px}
  #nowBox{border-radius:8px;padding:22px 18px;min-height:110px;
    color:#fff;display:flex;flex-direction:column;justify-content:center}
  #nowIdle{color:#999}
  #nowFrom{font-size:1.1em;color:#ffb02e;margin-bottom:8px;
    text-shadow:0 2px 10px rgba(0,0,0,.55)}
  #nowTextIn{font-size:2em;font-weight:bold;line-height:1.25;
    text-shadow:0 2px 12px rgba(0,0,0,.55);overflow-wrap:break-word}
  #nowImg{max-width:100%;max-height:55vh;object-fit:contain;
    display:block;margin:0 auto}
  #nowPhotoFrom{font-size:1.1em;color:#ffb02e;margin-top:10px;
    text-shadow:0 2px 10px rgba(0,0,0,.55)}
  #nowCaption{font-size:1.25em;font-weight:bold;margin-top:4px;
    text-shadow:0 2px 12px rgba(0,0,0,.55)}
  #nowWhen{font-size:.9em;color:#bbb;margin-top:10px}
</style></head>
<body>
<header>
  <img src="{{ icon }}" alt="">
  <div>
    <h1>TV Messenger Admin</h1>
    <div class="sub">Version {{ version }}
      {% if ip %}&middot; this Pi: {{ ip }}{% endif %} &middot;
      {% if st.showing %}message showing now{% else %}idle{% endif %}
      &middot; ntfy {% if cfg.ntfy_topic %}on{% else %}off{% endif %}
      {% if update.available %}&middot; <b class="warn">update available:
      {{ update.remote }}</b>{% endif %}</div>
  </div>
</header>

<section style="--a:#ffb02e" id="send">
  <h2>Send a message</h2>
  <div id="nowBox" style="background:{{ bg }}">
    <div id="nowIdle">Nothing showing right now.</div>
    <div id="nowText" style="display:none">
      <div id="nowFrom"></div>
      <div id="nowTextIn"></div>
    </div>
    <div id="nowPhoto" style="display:none">
      <img id="nowImg" alt="">
      <div id="nowPhotoFrom"></div>
      <div id="nowCaption"></div>
    </div>
    <div id="nowWhen" style="display:none"></div>
  </div>
  <p class="hint">What this Pi is putting on the TV right now,
  refreshed on its own. It mirrors the Pi's own screen: if someone
  switches the TV to another input, this still shows what the Pi
  is presenting on its input.</p>
  <form method="post" action="/admin/test-message">
    <label>Message text</label>
    <input type="text" name="text" placeholder="Test message"
           maxlength="300">
    <label>From</label>
    <input type="text" name="sender" value="{{ cfg.default_sender }}"
           maxlength="40">
    <button type="submit">Send to the TV</button>
  </form>
  <p class="hint">Runs the full cycle: takeover, hold, repeats, return
  home (and back to sleep if the Pi woke the TV).</p>
  <form method="post" action="/admin/photo"
        enctype="multipart/form-data">
    <label>Or send a photo</label>
    <input type="file" name="photo" accept="image/*">
    <label>Caption (optional - shown along the bottom)</label>
    <input type="text" name="caption" maxlength="300">
    <label>From</label>
    <input type="text" name="sender" value="{{ cfg.default_sender }}"
           maxlength="40">
    <button type="submit">Send photo to the TV</button>
  </form>
  <p class="hint">JPEG, PNG, GIF or WebP, up to 15 MB. The photo
  fills the screen with the sender name and caption along the
  bottom, with the same chime and timing as a message. From a
  phone, attaching a photo to an ntfy message does the same
  thing.</p>
</section>

<details class="sec" style="--a:#b197fc" id="tv">
  <summary><h2>TV Setup (CEC)</h2></summary>
  <p class="hint">CEC is how this Pi talks to the TV over the HDMI
  cable: switch to me, switch back, power on, power off. Every TV
  model speaks a slightly different dialect, so a new TV is set up
  in three steps, in this order: <b>1. Scan</b> (find out what is
  plugged in), <b>2. Take</b> (prove the Pi can grab the screen),
  <b>3. Return</b> (find the command that hands the TV back). Do
  them in order - each step uses what the step before it found.</p>

  <h3>Step 1 - Scan: what is plugged into the TV?</h3>
  <p class="hint">Scan asks the TV to list everything on its HDMI
  ports. It takes about 15 seconds. Each device shows an address
  that is really just its HDMI port: 1.0.0.0 is HDMI 1, 2.0.0.0 is
  HDMI 2, and the TV itself is 0.0.0.0. Find this Pi and the home
  source (usually the Roku) in the list, then fill in the three
  boxes below from it and save. Steps 2 and 3 cannot work until
  these addresses match the ports the cables are actually in.</p>
  <form method="post" action="/admin/cec">
    <button type="submit" name="action" value="scan">Scan the CEC
    bus</button>
  </form>
  {% if scan %}
  <table>
    <tr><th>#</th><th>Device</th><th>Address</th><th>Vendor</th>
        <th>Name</th><th>Power</th></tr>
    {% for d in scan %}
    <tr><td>{{ d.num }}</td><td>{{ d.name }}</td><td>{{ d.phys }}</td>
        <td>{{ d.vendor }}</td><td>{{ d.osd }}</td>
        <td>{{ d.power }}</td></tr>
    {% endfor %}
  </table>
  <p class="hint">Scanned {{ scan_at }}. The address is the HDMI port:
  1.0.0.0 is HDMI 1, 2.0.0.0 is HDMI 2.</p>
  {% endif %}
  <form method="post" action="/admin/save">
    <input type="hidden" name="section" value="tv">
    <input type="hidden" name="tv_part" value="addresses">
    <label>This Pi's address - the HDMI port this Pi is plugged
    into, from the scan (2.0.0.0 if it is in HDMI 2)</label>
    <input type="text" name="pi_phys" value="{{ cfg.pi_phys }}"
           pattern="[0-9]\\.[0-9]\\.[0-9]\\.[0-9]">
    <label>Home source address - the HDMI port the Roku (or cable
    box) is plugged into, from the scan</label>
    <input type="text" name="home_phys" value="{{ cfg.home_phys }}"
           pattern="[0-9]\\.[0-9]\\.[0-9]\\.[0-9]">
    <label>Home source logical address - the # in the first column
    of the scan for the home source's row (the TV is 0, players are
    usually 4, 8 or 11)</label>
    <input type="number" name="home_logical" min="0" max="15"
           value="{{ cfg.home_logical }}">
    <button type="submit">Save addresses</button>
  </form>

  <h3>Step 2 - Take: can the Pi grab the screen?</h3>
  <p class="hint">Press Take screen and watch the TV: it should
  switch to this Pi and show the clock. That one switch is the
  whole product - every message starts with it. If the TV does not
  switch, the usual causes are the TV's own CEC setting being off
  (Samsung calls it Anynet+, LG calls it Simplink - turn it on in
  the TV's settings) or a Step 1 address that does not match the
  port the cable is in. Power on and Standby are here too: they
  prove the Pi can wake the TV and put it back to sleep, which it
  does around messages.</p>
  <form method="post" action="/admin/cec">
    <button type="submit" name="action" value="take">Take
    screen</button>
    <button type="submit" name="action" value="power_on"
            class="plain">Power on</button>
    <button type="submit" name="action" value="standby"
            class="plain">Standby</button>
  </form>

  <h3>Step 3 - Return: find the way back home</h3>
  <p class="hint">After a message, the Pi has to hand the TV back
  to the home source - and TVs are picky about how they are asked,
  so there are four commands to try, most likely first. Testing is
  safe: a test just tries the command once, live, and saves
  nothing. First Take the screen (Step 2), then press a Test
  button and watch the TV - did it go back to the Roku? Work down
  the list until one works. For example, the Samsung this was set
  up on ignored #1 completely and obeyed #2.</p>
  <form method="post" action="/admin/cec">
    {% for key, label in methods %}
    <button type="submit" name="action" value="return:{{ key }}"
            class="plain">Test {{ loop.index }}: {{ label }}</button>
    {% endfor %}
  </form>
  <p class="hint">Found the one that works? Save it here - this
  radio button is what every real message will use from now on.
  Nothing is final until you save it.</p>
  <form method="post" action="/admin/save">
    <input type="hidden" name="section" value="tv">
    <input type="hidden" name="tv_part" value="return">
    {% for key, label in methods %}
    <div class="ladder">
      <input type="radio" name="return_method" value="{{ key }}"
             id="rm_{{ key }}"
             {% if cfg.return_method == key %}checked{% endif %}>
      <label for="rm_{{ key }}">{{ loop.index }}. {{ label }}</label>
    </div>
    {% endfor %}
    <div class="check"><input type="checkbox" name="wake_home_on_return"
      id="whor" {% if cfg.wake_home_on_return %}checked{% endif %}>
      <label for="whor">Poke the home source awake just before
      returning. A source that has gone to sleep can refuse the
      switch back, so leave this on unless it causes trouble.</label></div>
    <button type="submit">Save return method</button>
  </form>
</details>

<details class="sec" style="--a:#3bc9db" id="ntfy">
  <summary><h2>Phone sending (ntfy)</h2></summary>
  <p class="hint">How the family sends messages: each person puts
  the free <b>ntfy</b> app on their phone and subscribes to this
  box's topic - the topic is the address and the password in one.
  To subscribe: install ntfy (Play Store or App Store), open it,
  tap + (Subscribe to topic), type the topic below exactly, and
  tap Subscribe. From then on, sending is like texting: open the
  topic in the app, type, send - it lands on the TV, and a photo
  attaches the same way. One iPhone catch: the iOS app can
  subscribe and read, but it cannot compose a message, so on an
  iPhone send from the browser instead - open ntfy.sh followed by
  / and the topic name in Safari and type there. Subscribe to the
  Ack topic below as well if you want Mom's "I saw it" button
  presses to reach your phone.</p>
  <form method="post" action="/admin/save">
    <input type="hidden" name="section" value="ntfy">
    <label>Topic (the family secret - anyone who knows it can send and
    read)</label>
    <input type="text" name="ntfy_topic" value="{{ cfg.ntfy_topic }}">
    <p class="hint">Share it like a password: anyone who knows it
    can put a message on the TV and read what others send. A topic
    change takes effect after an Update/restart in System
    below.</p>
    <label>Server</label>
    <input type="text" name="ntfy_server" value="{{ cfg.ntfy_server }}">
    <p class="hint">The public ntfy.sh server is right for almost
    everyone. Each phone's app must use this same server.</p>
    <label>Default sender name (used when a message has no title)</label>
    <input type="text" name="default_sender"
           value="{{ cfg.default_sender }}">
    <p class="hint">When you send from the app, the message's title
    becomes the "Message from" name on the TV; this default covers
    messages sent without a title.</p>
    <label>Ack topic (where the big button reports "I saw it" -
    the Mom-to-family topic)</label>
    <input type="text" name="ack_topic" value="{{ cfg.ack_topic }}">
    <label>Button GPIO (BCM number, 2-27)</label>
    <input type="text" name="button_gpio"
           value="{{ cfg.button_gpio }}">
    <div class="ladder">
      <input type="checkbox" name="button_enabled" id="btn_en"
             {% if cfg.button_enabled %}checked{% endif %}>
      <label for="btn_en">Ack button enabled</label>
    </div>
    <p class="hint">Ack button: {% if button.active %}watching GPIO
    {{ cfg.button_gpio }}{% else %}not active (disabled, or the GPIO
    could not be opened - the service log says why){% endif %}.
    {% if st.last_ack %}Last ack at {{ st.last_ack }}.{% endif %}
    Button and ack-topic changes take effect after a restart
    (Update now, or reboot).</p>
    <div class="ladder">
      <input type="checkbox" name="filter_on" id="flt_on"
             {% if cfg.filter_on %}checked{% endif %}>
      <label for="flt_on">Star out bad words in messages and
      photo captions</label>
    </div>
    <label>Extra words to star out (comma separated)</label>
    <input type="text" name="filter_extra"
           value="{{ cfg.filter_extra }}">
    <p class="hint">The word filter applies from the next message
    on - no restart needed.</p>
    <button type="submit">Save ntfy</button>
  </form>
</details>

<details class="sec" style="--a:#51cf66" id="chime">
  <summary><h2>Chime</h2></summary>
  <form method="post" action="/admin/chime">
    <div class="check"><input type="checkbox" name="chime" id="chimeOn"
      {% if cfg.chime %}checked{% endif %}>
      <label for="chimeOn">Chime when a message appears</label></div>
    {% for key, spec in presets.items() %}
    <div class="preset">
      <input type="radio" name="chime_preset" value="{{ key }}"
             id="cp_{{ key }}"
             {% if cfg.chime_preset == key %}checked{% endif %}>
      <label for="cp_{{ key }}">{{ spec[0] }}</label>
      <button type="submit" name="audition" value="{{ key }}"
              class="plain">Play on TV</button>
    </div>
    {% endfor %}
    <div class="row"><label>Volume</label>
      <input type="range" name="chime_volume_pct" min="10" max="100"
             step="5" value="{{ (cfg.chime_volume * 100)|round|int }}"
             data-out="oVol">
      <output id="oVol">{{ (cfg.chime_volume * 100)|round|int }}</output>
      <span class="unit">%</span></div>
    <div class="row"><label>Note length</label>
      <input type="range" name="chime_scale_pct" min="60" max="180"
             step="10" value="{{ (cfg.chime_scale * 100)|round|int }}"
             data-out="oLen">
      <output id="oLen">{{ (cfg.chime_scale * 100)|round|int }}</output>
      <span class="unit">%</span></div>
    <button type="submit">Save chime</button>
  </form>
  <p class="hint">Play uses the slider values above, so you can try a
  sound at different loudness and length before saving it. The chime
  comes out of the TV speakers only while the TV is showing this Pi -
  use TV Setup's Step 2 (Take screen) first, then Play. Low, long sounds
  carry best for hearing loss.</p>
</details>

<details class="sec" style="--a:#4da3ff" id="timing">
  <summary><h2>Message timing</h2></summary>
  <form method="post" action="/admin/save">
    <input type="hidden" name="section" value="timing">
    <label>Display mode</label>
    <div class="ladder">
      <input type="radio" name="display_mode" value="repeat" id="dm_rep"
        {% if cfg.display_mode == 'repeat' %}checked{% endif %}>
      <label for="dm_rep">Repeat showings - show, return, repeat as
      set below</label>
    </div>
    <div class="ladder">
      <input type="radio" name="display_mode" value="repeat_if_off"
        id="dm_off"
        {% if cfg.display_mode == 'repeat_if_off' %}checked{% endif %}>
      <label for="dm_off">Repeat only if the TV was off - if it was
      already on, one showing (she is probably watching)</label>
    </div>
    <div class="ladder">
      <input type="radio" name="display_mode" value="stay" id="dm_stay"
        {% if cfg.display_mode == 'stay' %}checked{% endif %}>
      <label for="dm_stay">Show once and stay - stays on screen until
      she switches back, or the stay timer restores things</label>
    </div>
    <div class="row"><label>Time on screen</label>
      <input type="range" name="hold_minutes" min="0.5" max="15"
             step="0.5" value="{{ cfg.hold_minutes }}" data-out="oHold">
      <output id="oHold">{{ cfg.hold_minutes }}</output>
      <span class="unit">min</span></div>
    <div class="row"><label>Repeat showings</label>
      <input type="range" name="repeats" min="0" max="3" step="1"
             value="{{ cfg.repeats }}" data-out="oRep">
      <output id="oRep">{{ cfg.repeats }}</output>
      <span class="unit">extra</span></div>
    <div class="row"><label>Gap between</label>
      <input type="range" name="repeat_gap_minutes" min="1" max="30"
             step="1" value="{{ cfg.repeat_gap_minutes }}"
             data-out="oGap">
      <output id="oGap">{{ cfg.repeat_gap_minutes }}</output>
      <span class="unit">min</span></div>
    <div class="row"><label>Stay restore after</label>
      <input type="range" name="stay_minutes" min="5" max="120"
             step="5" value="{{ cfg.stay_minutes }}" data-out="oStay">
      <output id="oStay">{{ cfg.stay_minutes }}</output>
      <span class="unit">min</span></div>
    <div class="check"><input type="checkbox" name="wake_tv" id="wake_tv"
      {% if cfg.wake_tv %}checked{% endif %}>
      <label for="wake_tv">Wake the TV if it is off</label></div>
    <div class="check"><input type="checkbox" name="return_to_standby"
      id="rts" {% if cfg.return_to_standby %}checked{% endif %}>
      <label for="rts">Put the TV back to sleep afterwards (only if the
      Pi woke it)</label></div>
    <button type="submit">Save timing</button>
  </form>
</details>

<details class="sec" style="--a:#e599f7" id="look">
  <summary><h2>Look</h2></summary>
  <form method="post" action="/admin/save">
    <input type="hidden" name="section" value="look">
    <label>Screen background (changes on the TV within a couple of
    seconds)</label>
    {% for key, spec in bg_presets.items() %}
    <div class="ladder">
      <input type="radio" name="bg_style" value="{{ key }}"
             id="bg_{{ key }}"
             {% if cfg.bg_style == key %}checked{% endif %}>
      <span style="display:inline-block;width:26px;height:26px;
            border-radius:6px;border:1px solid #555;
            background:{{ spec[1] }}"></span>
      <label for="bg_{{ key }}">{{ spec[0] }}</label>
    </div>
    {% endfor %}
    <button type="submit">Save look</button>
  </form>
  <p class="hint">Emojis in a message (from the phone keyboard) show
  on the TV in color. The backgrounds are all dark on purpose, so the
  big white text stays easy to read.</p>
</details>

<details class="sec" style="--a:#ff8787" id="system"{% if update.available %} open{% endif %}>
  <summary><h2>System</h2></summary>
  <p>Version {{ version }}.
  {% if update.available %} <b class="warn">Update available:
  {{ update.remote }}</b> (checked {{ update.checked }}).
  {% elif update.error %} Update check failed: {{ update.error }}
  (checked {{ update.checked }}).
  {% elif update.checked %} Up to date (checked {{ update.checked }}).
  {% else %} Update not checked yet.{% endif %}</p>
  <form method="post" action="/admin/update-check">
    <button type="submit" class="plain">Check for update</button>
  </form>
  <form method="post" action="/admin/update-now">
    <button type="submit">Update now (pull latest code + restart)</button>
  </form>
  <form method="post" action="/admin/reboot">
    <button type="submit" class="plain">Reboot the Pi</button>
  </form>
  <form method="post" action="/admin/shutdown"
        onsubmit="return confirm('Shut down the Pi? It stays off until someone switches its power off and on again.')">
    <button type="submit" class="plain">Shut down the Pi</button>
  </form>
  <p class="hint">Shut down turns the Pi off completely - bring it
  back by switching its power off and on.
  {% if ip %}This Pi's admin address:
  http://{{ ip }}:{{ port }}/admin (tvmsg.local:{{ port }} works
  too). {% endif %}Machine-readable status for Project Finder:
  <a href="/api/status" style="color:#3bc9db">/api/status</a></p>
</details>

<script>
document.querySelectorAll('input[type=range]').forEach(function(r){
  var o = document.getElementById(r.getAttribute('data-out'));
  if(o) r.addEventListener('input', function(){ o.textContent = r.value; });
});
var nowPhotoSeq = 0;
function pollNow(){
  fetch('/state').then(function(r){return r.json()}).then(function(s){
    var box = document.getElementById('nowBox'),
        idle = document.getElementById('nowIdle'),
        txt = document.getElementById('nowText'),
        pho = document.getElementById('nowPhoto'),
        when = document.getElementById('nowWhen');
    if(s.bg) box.style.background = s.bg;
    if(!s.showing){
      idle.style.display = ''; txt.style.display = 'none';
      pho.style.display = 'none'; when.style.display = 'none';
      return;
    }
    idle.style.display = 'none'; when.style.display = '';
    when.textContent = 'Received ' + s.received;
    if(s.kind === 'photo'){
      txt.style.display = 'none'; pho.style.display = '';
      if(s.photo !== nowPhotoSeq){
        nowPhotoSeq = s.photo;
        document.getElementById('nowImg').src = '/photo?n=' + s.photo;
      }
      document.getElementById('nowPhotoFrom').textContent =
        'Photo from ' + s.sender;
      var cap = document.getElementById('nowCaption');
      cap.textContent = s.text || '';
      cap.style.display = s.text ? '' : 'none';
    } else {
      pho.style.display = 'none'; txt.style.display = '';
      document.getElementById('nowFrom').textContent =
        'Message from ' + s.sender;
      document.getElementById('nowTextIn').textContent = s.text || '';
    }
  }).catch(function(){});
}
setInterval(pollNow, 1500); pollNow();
function openFromHash(){
  var el = document.getElementById(location.hash.slice(1));
  if(el && el.tagName === 'DETAILS') el.open = true;
}
openFromHash();
window.addEventListener('hashchange', openFromHash);
</script>
</body></html>"""


app = Flask(__name__)
# A little headroom over the photo cap for the multipart framing.
app.config["MAX_CONTENT_LENGTH"] = MAX_PHOTO_BYTES + 1024 * 1024
SCAN_STATE = {"rows": [], "at": ""}


def _f(v, lo, hi, default):
    try:
        return min(hi, max(lo, float(v)))
    except (TypeError, ValueError):
        return default


def _i(v, lo, hi, default):
    try:
        return min(hi, max(lo, int(float(v))))
    except (TypeError, ValueError):
        return default


def _arg(name):
    v = request.args.get(name)
    return v if v not in (None, "") else None


@app.route("/")
def display():
    return render_template_string(DISPLAY_HTML, icon=ICON,
                                  chime=bool(CFG["chime"]), bg=bg_css())


@app.route("/state")
def state():
    st = MSG.state()
    st["bg"] = bg_css()
    st["ip"] = lan_ip()
    st["ssid"] = wifi_ssid()
    st["port"] = PORT
    return jsonify(st)


@app.route("/chime.wav")
def chime_wav():
    return Response(render_chime(_arg("p"), _arg("v"), _arg("s")),
                    mimetype="audio/wav")


@app.route("/photo")
def photo():
    data, mime = MSG.current_photo()
    if not data:
        return Response("no photo", status=404)
    return Response(data, mimetype=mime,
                    headers={"Cache-Control": "no-store"})


@app.route("/message", methods=["POST"])
def message():
    data = request.get_json(silent=True) or request.form
    ok = MSG.show_message(data.get("text", ""), data.get("sender"))
    return jsonify({"ok": ok}), (200 if ok else 400)


@app.route("/api/status")
def api_status():
    return jsonify({
        "device": "tv-messenger",
        "version": VERSION,
        "ip": lan_ip(),
        "ssid": wifi_ssid(),
        "showing": MSG.state().get("showing", False),
        "ntfy": bool(CFG["ntfy_topic"]),
        "button": BUTTON["active"],
        "update_available": UPDATE["available"],
    })


@app.route("/health")
def health():
    return jsonify({"ok": True, "version": VERSION})


@app.route("/admin")
def admin():
    return render_template_string(
        ADMIN_HTML, icon=ICON, cfg=CFG, version=VERSION, ip=lan_ip(),
        port=PORT, update=UPDATE,
        scan=SCAN_STATE["rows"], scan_at=SCAN_STATE["at"],
        methods=RETURN_METHODS, presets=CHIME_PRESETS,
        bg_presets=BG_PRESETS, st=MSG.state(), bg=bg_css(),
        button=BUTTON)


@app.route("/admin/save", methods=["POST"])
def admin_save():
    f = request.form
    section = f.get("section", "")
    if section == "timing":
        if f.get("display_mode") in ("repeat", "repeat_if_off", "stay"):
            CFG["display_mode"] = f["display_mode"]
        CFG["hold_minutes"] = _f(f.get("hold_minutes"), 0.5, 15,
                                 CFG["hold_minutes"])
        CFG["repeats"] = _i(f.get("repeats"), 0, 3, CFG["repeats"])
        CFG["repeat_gap_minutes"] = _f(f.get("repeat_gap_minutes"), 1,
                                       30, CFG["repeat_gap_minutes"])
        CFG["stay_minutes"] = _f(f.get("stay_minutes"), 5, 120,
                                 CFG["stay_minutes"])
        CFG["wake_tv"] = "wake_tv" in f
        CFG["return_to_standby"] = "return_to_standby" in f
    elif section == "tv":
        # The TV section saves in two parts (Step 1 addresses,
        # Step 3 return) so one part's submit cannot clobber the
        # other's checkbox; a submit with no tv_part (an old cached
        # page) still saves everything, as before.
        part = f.get("tv_part", "")
        if part in ("", "addresses"):
            if re.match(r"^[0-9]\.[0-9]\.[0-9]\.[0-9]$",
                        f.get("pi_phys", "")):
                CFG["pi_phys"] = f["pi_phys"]
            if re.match(r"^[0-9]\.[0-9]\.[0-9]\.[0-9]$",
                        f.get("home_phys", "")):
                CFG["home_phys"] = f["home_phys"]
            CFG["home_logical"] = _i(f.get("home_logical"), 0, 15,
                                     CFG["home_logical"])
        if part in ("", "return"):
            CFG["wake_home_on_return"] = "wake_home_on_return" in f
            if f.get("return_method") in RETURN_METHOD_KEYS:
                CFG["return_method"] = f["return_method"]
    elif section == "look":
        if f.get("bg_style") in BG_PRESETS:
            CFG["bg_style"] = f["bg_style"]
    elif section == "ntfy":
        CFG["ntfy_topic"] = f.get("ntfy_topic", "").strip()
        CFG["ntfy_server"] = (f.get("ntfy_server", "").strip()
                              or "https://ntfy.sh")
        CFG["default_sender"] = (f.get("default_sender", "").strip()
                                 or "Mark")
        CFG["ack_topic"] = f.get("ack_topic", "").strip()
        CFG["button_gpio"] = _i(f.get("button_gpio"), 2, 27,
                                CFG["button_gpio"])
        CFG["button_enabled"] = "button_enabled" in f
        CFG["filter_on"] = "filter_on" in f
        CFG["filter_extra"] = f.get("filter_extra", "").strip()
    save_config()
    return redirect("/admin#" + (section or ""), code=303)


@app.route("/admin/chime", methods=["POST"])
def admin_chime():
    f = request.form
    volume = _f(f.get("chime_volume_pct"), 10, 100, 90) / 100.0
    scale = _f(f.get("chime_scale_pct"), 60, 180, 100) / 100.0
    if "audition" in f:
        # Play on the TV with the on-screen slider values; do not save.
        MSG.test_chime(preset=f["audition"], volume=volume, scale=scale)
        return redirect("/admin#chime", code=303)
    CFG["chime"] = "chime" in f
    if f.get("chime_preset") in CHIME_PRESETS:
        CFG["chime_preset"] = f["chime_preset"]
    CFG["chime_volume"] = volume
    CFG["chime_scale"] = scale
    save_config()
    return redirect("/admin#chime", code=303)


@app.route("/admin/test-message", methods=["POST"])
def admin_test_message():
    MSG.show_message(request.form.get("text") or "Test message",
                     request.form.get("sender") or None)
    return redirect("/admin#send", code=303)


@app.route("/admin/photo", methods=["POST"])
def admin_photo():
    f = request.files.get("photo")
    if f is not None:
        MSG.show_photo(f.read(MAX_PHOTO_BYTES + 1),
                       request.form.get("caption", ""),
                       request.form.get("sender") or None)
    return redirect("/admin#send", code=303)


@app.route("/admin/cec", methods=["POST"])
def admin_cec():
    action = request.form.get("action", "")
    if action == "scan":
        SCAN_STATE["rows"] = CEC.scan()
        SCAN_STATE["at"] = datetime.now().strftime("%I:%M %p")
    elif action == "take":
        CEC.take_screen()
    elif action == "power_on":
        CEC.power_on()
    elif action == "standby":
        CEC.standby()
    elif action.startswith("return:"):
        CEC.return_home(action.split(":", 1)[1])
    return redirect("/admin#tv", code=303)


@app.route("/admin/update-check", methods=["POST"])
def admin_update_check():
    check_update()
    return redirect("/admin#system", code=303)


@app.route("/admin/update-now", methods=["POST"])
def admin_update_now():
    try:
        subprocess.run(["systemctl", "--user", "start", "--no-block",
                        "tvmsg-update.service"], timeout=10)
    except Exception as e:
        print(f"update start failed: {e}", flush=True)
    return render_template_string(
        REFRESH_HTML, icon=ICON,
        msg="Updating and restarting - this page returns to admin "
            "when the service is back.")


@app.route("/admin/reboot", methods=["POST"])
def admin_reboot():
    def go():
        time.sleep(1.5)
        subprocess.run(["sudo", "-n", "/usr/bin/systemctl", "reboot"])
    threading.Thread(target=go, daemon=True).start()
    return render_template_string(
        REFRESH_HTML, icon=ICON,
        msg="Rebooting the Pi - back in about a minute.")


@app.route("/admin/shutdown", methods=["POST"])
def admin_shutdown():
    # The sudoers grant for poweroff is separate from reboot's; on a
    # Pi installed before v0.7.2 it is missing, so check first and
    # show the one-time fix instead of claiming a shutdown that
    # will not happen.
    try:
        allowed = subprocess.run(
            ["sudo", "-n", "-l", "/usr/bin/systemctl", "poweroff"],
            capture_output=True, timeout=10).returncode == 0
    except Exception:
        allowed = False
    if not allowed:
        return render_template_string(SHUTDOWN_SETUP_HTML, icon=ICON)
    def go():
        time.sleep(1.5)
        subprocess.run(["sudo", "-n", "/usr/bin/systemctl", "poweroff"])
    threading.Thread(target=go, daemon=True).start()
    return render_template_string(SHUTDOWN_HTML, icon=ICON)


if __name__ == "__main__":
    threading.Thread(target=ntfy_loop, daemon=True).start()
    threading.Thread(target=update_loop, daemon=True).start()
    threading.Thread(target=button_loop, daemon=True).start()
    app.run(host="0.0.0.0", port=PORT, threaded=True)
