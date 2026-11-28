#!/usr/bin/env python3
"""TV Messenger - put Mark's messages on Brenda's TV.

A message arrives (ntfy push, local API, or the admin page). The service
uses HDMI-CEC to switch the TV to this Pi's input, shows the message
full-screen via the kiosk page, holds it, optionally repeats it, then
routes the TV back to the home input (the Roku). If the Pi woke the TV,
it can put it back to sleep afterwards.

CEC facts proven on the bench (Nov 27, 2026, Vizio test TV):
  - `standby 0` powers the TV off; `on 0` powers it on, landing on the
    home/last input (NOT on the Pi) - so a takeover needs the `as` step.
  - `as` (Active Source) switches the TV to the Pi.
  - Set Stream Path and Inactive Source were IGNORED by the Vizio.
    Return home works via a Routing Change broadcast (opcode 0x80):
    tx 1F:80:<pi phys>:<home phys>

Set TVMSG_CEC_DRYRUN=1 to log CEC commands instead of executing them
(bench debugging and off-device testing).
"""

import json
import os
import subprocess
import threading
import time
import urllib.request
import urllib.error
from datetime import datetime

from flask import Flask, request, jsonify, render_template_string

VERSION = "0.1.0"
BASE = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.environ.get("TVMSG_CONFIG", os.path.join(BASE, "config.json"))
DRYRUN = os.environ.get("TVMSG_CEC_DRYRUN") == "1"
PORT = int(os.environ.get("TVMSG_PORT", "8080"))

DEFAULTS = {
    "pi_phys": "2.0.0.0",        # this Pi's HDMI physical address (HDMI 2)
    "home_phys": "1.0.0.0",      # home source physical address (HDMI 1, Roku)
    "hold_minutes": 3.0,         # how long a message stays on screen
    "repeats": 2,                # extra showings after the first (0 = once)
    "repeat_gap_minutes": 10.0,  # gap between showings
    "wake_tv": True,             # power the TV on if it is off
    "return_to_standby": True,   # if we woke the TV, put it back to sleep
    "chime": True,               # play the chime when a message appears
    "ntfy_topic": "",            # private ntfy topic; empty disables ntfy
    "ntfy_server": "https://ntfy.sh",
    "default_sender": "Mark",
    "tv_warmup_seconds": 4,      # delay after power-on before switching
}


def load_config():
    cfg = dict(DEFAULTS)
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH) as f:
                cfg.update(json.load(f))
        except (OSError, ValueError) as e:
            print(f"config load failed, using defaults: {e}", flush=True)
    return cfg


CFG = load_config()


def phys_bytes(phys):
    """'2.0.0.0' -> (0x20, 0x00)"""
    p = [int(x) for x in phys.split(".")]
    return (p[0] << 4) | p[1], (p[2] << 4) | p[3]


class Cec:
    """Thin wrapper over cec-client, one-shot mode (proven on the bench)."""

    def _send(self, cmd):
        print(f"CEC >> {cmd}" + (" (dryrun)" if DRYRUN else ""), flush=True)
        if DRYRUN:
            return ""
        try:
            r = subprocess.run(
                ["cec-client", "-s", "-d", "1"],
                input=cmd + "\n", capture_output=True, text=True, timeout=30,
            )
            return r.stdout or ""
        except (OSError, subprocess.TimeoutExpired) as e:
            print(f"CEC send failed: {e}", flush=True)
            return ""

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

    def return_home(self):
        a, b = phys_bytes(CFG["pi_phys"])
        c, d = phys_bytes(CFG["home_phys"])
        self._send(f"tx 1F:80:{a:02X}:{b:02X}:{c:02X}:{d:02X}")


CEC = Cec()


class Messenger:
    """Owns the display cycle: takeover -> hold -> (gap -> show)* -> return."""

    def __init__(self):
        self.lock = threading.Lock()
        self.current = None      # dict(text, sender, received, showing)
        self._cycle_thread = None

    def show_message(self, text, sender):
        text = (text or "").strip()
        if not text:
            return False
        with self.lock:
            self.current = {
                "text": text,
                "sender": sender or CFG["default_sender"],
                "received": datetime.now().strftime("%I:%M %p"),
                "showing": False,
            }
            if self._cycle_thread and self._cycle_thread.is_alive():
                # A cycle is already running; it will pick up the new text
                # at its next showing.
                return True
            self._cycle_thread = threading.Thread(target=self._cycle,
                                                  daemon=True)
            self._cycle_thread.start()
            return True

    def _set_showing(self, flag):
        with self.lock:
            if self.current:
                self.current["showing"] = flag

    def _cycle(self):
        woke_tv = False
        try:
            if CEC.power_status() != "on":
                if not CFG["wake_tv"]:
                    return
                CEC.power_on()
                woke_tv = True
                time.sleep(float(CFG["tv_warmup_seconds"]))
            showings = 1 + max(0, int(CFG["repeats"]))
            for i in range(showings):
                if i > 0:
                    time.sleep(float(CFG["repeat_gap_minutes"]) * 60)
                CEC.take_screen()
                self._set_showing(True)
                time.sleep(float(CFG["hold_minutes"]) * 60)
                self._set_showing(False)
                CEC.return_home()
        finally:
            with self.lock:
                self.current = None
            if woke_tv and CFG["return_to_standby"]:
                CEC.standby()

    def state(self):
        with self.lock:
            if not self.current:
                return {"showing": False}
            return dict(self.current)


MSG = Messenger()


def ntfy_loop():
    topic = CFG["ntfy_topic"].strip()
    if not topic:
        print("ntfy disabled (no topic configured)", flush=True)
        return
    url = f"{CFG['ntfy_server'].rstrip('/')}/{topic}/json"
    print(f"ntfy subscribing: {CFG['ntfy_server']}/{topic}", flush=True)
    backoff = 5
    while True:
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
                    if evt.get("event") == "message":
                        MSG.show_message(evt.get("message", ""),
                                         evt.get("title") or None)
        except (urllib.error.URLError, OSError, TimeoutError) as e:
            print(f"ntfy connection lost ({e}); retry in {backoff}s",
                  flush=True)
            time.sleep(backoff)
            backoff = min(backoff * 2, 300)


DISPLAY_HTML = """<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>TV Messenger</title>
<style>
  html,body{margin:0;height:100%;background:#000;color:#fff;
    font-family:Verdana,Arial,sans-serif;overflow:hidden}
  #idle{height:100%;display:flex;flex-direction:column;align-items:center;
    justify-content:center;color:#888}
  #clock{font-size:9vw;color:#bbb}
  #date{font-size:3vw;margin-top:1vh}
  #idle .note{font-size:2.2vw;margin-top:4vh}
  #idle .admin{font-size:1.8vw;margin-top:1.5vh;color:#666}
  #msg{height:100%;display:none;flex-direction:column;padding:4vh 5vw;
    box-sizing:border-box}
  #from{font-size:3.4vw;color:#ffb02e;margin-bottom:2.5vh}
  #text{flex:1;display:flex;align-items:center;font-weight:bold;
    line-height:1.25}
  #when{font-size:2.2vw;color:#999;margin-top:2.5vh}
</style></head>
<body>
  <div id="idle">
    <div id="clock">--:--</div>
    <div id="date"></div>
    <div class="note">No new messages</div>
    <div class="admin">Admin: http://tvmsg.local:8080/admin</div>
  </div>
  <div id="msg">
    <div id="from"></div>
    <div id="text"></div>
    <div id="when"></div>
  </div>
<script>
var lastReceived = "";
function fitText(el){
  var size = 12; el.style.fontSize = size + "vw";
  while(size > 2 && (el.scrollHeight > el.clientHeight ||
                     el.scrollWidth > el.clientWidth)){
    size -= 0.5; el.style.fontSize = size + "vw";
  }
}
function chime(){
  try{
    var ctx = new (window.AudioContext||window.webkitAudioContext)();
    [880, 1174].forEach(function(f, i){
      var o = ctx.createOscillator(), g = ctx.createGain();
      o.frequency.value = f; o.connect(g); g.connect(ctx.destination);
      var t = ctx.currentTime + i*0.25;
      g.gain.setValueAtTime(0.0001, t);
      g.gain.exponentialRampToValueAtTime(0.4, t+0.03);
      g.gain.exponentialRampToValueAtTime(0.0001, t+0.6);
      o.start(t); o.stop(t+0.65);
    });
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
        msg = document.getElementById('msg');
    if(s.showing){
      msg.style.display = 'flex'; idle.style.display = 'none';
      document.getElementById('from').textContent =
        'Message from ' + s.sender;
      var t = document.getElementById('text');
      if(t.textContent !== s.text){ t.textContent = s.text; fitText(t); }
      document.getElementById('when').textContent = 'Received ' + s.received;
      if(lastReceived !== s.received + s.text){
        lastReceived = s.received + s.text;
        if({{ 'true' if chime else 'false' }}) chime();
      }
    } else {
      msg.style.display = 'none'; idle.style.display = 'flex';
    }
  }).catch(function(){});
}
setInterval(poll, 1500); poll();
</script>
</body></html>"""

app = Flask(__name__)


@app.route("/")
def display():
    return render_template_string(DISPLAY_HTML, chime=bool(CFG["chime"]))


@app.route("/state")
def state():
    return jsonify(MSG.state())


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
        "showing": MSG.state().get("showing", False),
        "ntfy": bool(CFG["ntfy_topic"]),
    })


@app.route("/health")
def health():
    return jsonify({"ok": True, "version": VERSION})


if __name__ == "__main__":
    threading.Thread(target=ntfy_loop, daemon=True).start()
    app.run(host="0.0.0.0", port=PORT)
