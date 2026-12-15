#!/usr/bin/env python3
"""kbdlight - keyboard backlight animation manager for Apple MacBooks on Linux.

The MacBook backlight is a single white zone exposed by applesmc as
/sys/class/leds/smc::kbd_backlight (0-255). Per-key effects are impossible,
so every effect here drives the whole strip. The `reactive` effect reacts to
typing by reading /dev/input/event* (needs read access, see install.sh).

Usage:
    kbdlight                     launch the GTK4 GUI
    kbdlight --daemon            run the animation service (used by systemd)
    kbdlight --effect NAME       switch effect and start the service
    kbdlight --set key=value     change one setting (repeatable)
    kbdlight --get key           print one setting
    kbdlight --json              print the config as JSON
    kbdlight --status            config, LED path, write mode, key access
"""

import json
import math
import os
import random
import select
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path

UNIT = "kbdlight.service"
MAX_BRIGHTNESS = 255
FRAME = 0.025  # 40 fps

CANDIDATES = [
    "/sys/class/leds/smc::kbd_backlight/brightness",
    "/sys/class/leds/apple::kbd_backlight/brightness",
]

CONFIG = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "kbdlight" / "config.json"

EFFECTS = ["off", "steady", "breathe", "pulse", "swell", "strobe", "flicker", "reactive"]

DEFAULTS = {
    "effect": "breathe",
    "speed": 1.0,
    "max": 80,
    "min": 5,
    "gain": 1.0,
    "fade": 1.0,
    "delay": 0.0,
    "brightness_keys": True,
    "enabled": True,
}

NUMERIC = {"speed": float, "max": int, "min": int, "gain": float, "fade": float, "delay": float}
BOOLS = {"brightness_keys": bool, "enabled": bool}


# ---------------------------------------------------------------- config


def load_config():
    cfg = dict(DEFAULTS)
    try:
        data = json.loads(CONFIG.read_text())
    except (OSError, ValueError):
        return cfg
    for key in DEFAULTS:
        if key in data:
            cfg[key] = data[key]
    if cfg["effect"] not in EFFECTS:
        cfg["effect"] = DEFAULTS["effect"]
    cfg["speed"] = min(3.0, max(0.2, float(cfg["speed"])))
    cfg["gain"] = min(3.0, max(0.2, float(cfg["gain"])))
    cfg["fade"] = min(5.0, max(0.1, float(cfg["fade"])))
    cfg["delay"] = min(5.0, max(0.0, float(cfg["delay"])))
    cfg["max"] = min(100, max(0, int(cfg["max"])))
    cfg["min"] = min(100, max(0, int(cfg["min"])))
    cfg["brightness_keys"] = bool(cfg["brightness_keys"])
    cfg["enabled"] = bool(cfg["enabled"])
    return cfg


def save_config(cfg):
    CONFIG.parent.mkdir(parents=True, exist_ok=True)
    tmp = CONFIG.with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg, indent=2) + "\n")
    tmp.replace(CONFIG)


def coerce(key, raw):
    """Turn a CLI/GUI string into the right type for key."""
    if key in BOOLS:
        return str(raw).strip().lower() in ("1", "true", "yes", "on")
    if key in NUMERIC:
        return NUMERIC[key](raw)
    if key == "effect":
        value = str(raw).strip().lower()
        if value not in EFFECTS:
            raise ValueError(f"unknown effect; choose from: {', '.join(EFFECTS)}")
        return value
    raise KeyError(key)


def step_max(cfg, steps):
    """Apply brightness-key steps (+/-) to the animation ceiling."""
    cfg = dict(cfg)
    cfg["max"] = int(min(100, max(10, cfg["max"] + 5 * steps)))
    return cfg


def throttle_steps(steps, now, last, gap=0.12):
    """Collapse key autorepeat into at most one 5% step per `gap` seconds.

    Firmware repeats KBDILLUMUP/DOWN at ~30 Hz; applying every repeat slams the
    ceiling to its limit almost instantly. Returns (step, last_applied).
    """
    if not steps or now - last < gap:
        return 0, last
    return (1 if steps > 0 else -1), now


# --------------------------------------------------------------- hardware


class Backend:
    """Writes brightness directly when allowed, else via brightnessctl."""

    def __init__(self):
        self.path = next((p for p in CANDIDATES if os.path.exists(p)), None)
        self.device = os.path.basename(os.path.dirname(self.path)) if self.path else None
        self.direct = bool(self.path) and os.access(self.path, os.W_OK)
        self.last = None
        self.stamp = None

    def _stamp(self):
        try:
            return os.stat(self.path).st_mtime_ns
        except OSError:
            return None

    def set(self, value):
        value = int(max(0, min(MAX_BRIGHTNESS, value)))
        # logind also drives this LED for the brightness keys, so "I already
        # wrote that" is not proof the hardware still shows it. A changed mtime
        # means someone else wrote the node since we did.
        if value == self.last and (not self.direct or self._stamp() == self.stamp):
            return
        if self.direct:
            try:
                with open(self.path, "w") as fh:
                    fh.write(str(value))
            except OSError:
                self.direct = False
        if not self.direct and self.device:
            subprocess.run(
                ["brightnessctl", "-d", self.device, "set", str(value)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
        self.stamp = self._stamp()
        self.last = value


# ------------------------------------------------------------ input keys


EV_KEY = 1
KEY_A = 30
KEY_KBDILLUMTOGGLE = 228
KEY_KBDILLUMDOWN = 229
KEY_KBDILLUMUP = 230
BRIGHTNESS_KEYS = {KEY_KBDILLUMUP, KEY_KBDILLUMDOWN, KEY_KBDILLUMTOGGLE}
EVENT_FMT = "llHHi"
EVENT_SIZE = struct.calcsize(EVENT_FMT)


def _has_keys(path, wanted):
    """True when the device's key capability bitmap contains any wanted code."""
    try:
        bitmap = Path(path).read_text().split()
    except OSError:
        return False
    for code in wanted:
        word = code // (4 * 16)
        bit = code % (4 * 16)
        if word < len(bitmap) and int(bitmap[len(bitmap) - 1 - word], 16) >> bit & 1:
            return True
    return False


def parse_key_events(data):
    """Split a raw evdev read buffer into (presses, taps, repeats).

    `taps` and `repeats` are signed brightness-key steps: taps are physical
    presses, repeats are the firmware's autorepeat while a key is held.
    """
    presses = taps = repeats = 0
    for offset in range(0, len(data) - EVENT_SIZE + 1, EVENT_SIZE):
        _, _, etype, code, value = struct.unpack_from(EVENT_FMT, data, offset)
        if etype != EV_KEY or value == 0:
            continue
        if code in BRIGHTNESS_KEYS:
            if code == KEY_KBDILLUMTOGGLE:
                continue
            delta = 1 if code == KEY_KBDILLUMUP else -1
            if value == 2:
                repeats += delta
            else:
                taps += delta
        elif value in (1, 2):
            presses += 1
    return presses, taps, repeats


class KeyReader(threading.Thread):
    """Reads key events from every keyboard-like /dev/input/event* device."""

    def __init__(self):
        super().__init__(daemon=True)
        self.lock = threading.Lock()
        self.presses = 0
        self.taps = 0
        self.repeats = 0
        self.devices = []
        self.error = None

    @property
    def available(self):
        return bool(self.devices)

    def _scan(self):
        found = []
        for node in sorted(Path("/dev/input").glob("event*")):
            base = Path("/sys/class/input") / node.name / "device"
            try:
                name = (base / "name").read_text().strip()
            except OSError:
                continue
            # A real keyboard carries letter keys; the trackpad does not.
            if not _has_keys(base / "capabilities" / "key", [KEY_A]):
                continue
            try:
                fh = open(node, "rb", buffering=0)
            except OSError as exc:
                self.error = f"{node}: {exc.strerror}"
                continue
            os.set_blocking(fh.fileno(), False)
            found.append((node, name, fh))
        return found

    def run(self):
        last_scan = 0.0
        while True:
            now = time.monotonic()
            if now - last_scan > 10 or not self.devices:
                last_scan = now
                for _, _, fh in self.devices:
                    fh.close()
                self.devices = self._scan()
                if not self.devices:
                    time.sleep(2)
                    continue
            try:
                readable, _, _ = select.select([fh for _, _, fh in self.devices], [], [], 1.0)
            except (OSError, ValueError):
                self.devices = []
                continue
            for node, _, fh in self.devices:
                if fh not in readable:
                    continue
                try:
                    data = fh.read(EVENT_SIZE * 64)
                except OSError:
                    continue
                if not data:
                    continue
                presses, taps, repeats = parse_key_events(data)
                if presses or taps or repeats:
                    with self.lock:
                        self.presses += presses
                        self.taps += taps
                        self.repeats += repeats

    def take(self):
        with self.lock:
            presses, taps = self.presses, self.taps
            repeats = self.repeats
            self.presses = self.taps = self.repeats = 0
        return presses, taps, repeats


def probe_keys():
    """Check keyboard access without leaving device handles open."""
    reader = KeyReader()
    devices = reader._scan()
    for _, _, fh in devices:
        fh.close()
    if devices:
        return True, devices[0][1]
    return False, reader.error or "permission denied"


# --------------------------------------------------------------- effects


def _breathe(t, s):
    return 0.5 - 0.5 * math.cos(2 * math.pi * 0.25 * s * t)


def _pulse(t, s):
    p = (t * s) % 1.0
    a = math.exp(-(((p - 0.05) * 14) ** 2))
    b = 0.55 * math.exp(-(((p - 0.32) * 11) ** 2))
    return min(1.0, a + b)


def _swell(t, s):
    return ((t * 0.3 * s) % 1.0) ** 1.5


def _strobe(t, s):
    return 1.0 if (t * 2.0 * s) % 1.0 < 0.5 else 0.0


def _flicker(t, s, state):
    x = state.get("flicker", 0.6)
    x += random.uniform(-1, 1) * 0.06 * s
    x = max(0.3, min(1.0, x))
    state["flicker"] = x
    return x


def frame_value(cfg, t, state):
    """Return brightness 0-255 for time t (seconds)."""
    effect = cfg["effect"]
    lo = round(MAX_BRIGHTNESS * cfg["min"] / 100)
    hi = round(MAX_BRIGHTNESS * cfg["max"] / 100)
    hi = max(lo, hi)
    if effect == "off":
        return 0
    if effect == "steady":
        return hi
    s = cfg["speed"]
    if effect == "breathe":
        frac = _breathe(t, s)
    elif effect == "pulse":
        frac = _pulse(t, s)
    elif effect == "swell":
        frac = _swell(t, s)
    elif effect == "strobe":
        frac = _strobe(t, s)
    elif effect == "flicker":
        frac = _flicker(t, s, state)
    elif effect == "reactive":
        frac = state.get("heat", 0.0) ** 0.7
    else:
        frac = 1.0
    return lo + (hi - lo) * frac


def decay_heat(state, cfg, dt, presses):
    """Advance the reactive heat: instant attack per key, hold, then fall.

    `delay` is how long the glow stays put after the last keypress before the
    decay starts; `fade` is then the time it takes to fall to ~2% of full.
    """
    heat = state.get("heat", 0.0)
    if presses:
        heat = min(1.0, heat + 0.35 * min(presses, 4) ** 0.5 * cfg["gain"])
        state["quiet"] = 0.0
    else:
        state["quiet"] = state.get("quiet", 0.0) + dt
    if state["quiet"] >= cfg["delay"]:
        rate = 3.912 / max(0.1, cfg["fade"])
        heat *= math.exp(-rate * dt)
    if heat < 0.004:
        heat = 0.0
    state["heat"] = heat


# ---------------------------------------------------------------- daemon


def run_daemon():
    backend = Backend()
    cfg = load_config()
    mtime = CONFIG.stat().st_mtime if CONFIG.exists() else 0.0
    state = {}
    reader = KeyReader()
    reader.start()
    start = time.monotonic()
    checked = 0.0
    previous = start
    last_step = 0.0
    warned = False

    while True:
        now = time.monotonic()
        dt = min(0.2, now - previous)
        previous = now

        if now - checked >= 0.4:
            checked = now
            try:
                current = CONFIG.stat().st_mtime
            except OSError:
                current = 0.0
            if current != mtime:
                mtime = current
                cfg = load_config()

        presses, taps, repeats = reader.take()
        step = 0
        if cfg["brightness_keys"]:
            # Taps are always honoured so nothing feels dropped; only the
            # firmware's ~30 Hz autorepeat is throttled into a usable ramp.
            step = taps
            repeat_step, last_step = throttle_steps(repeats, now, last_step)
            step += repeat_step
        if step:
            cfg = step_max(cfg, step)
            save_config(cfg)
            try:
                mtime = CONFIG.stat().st_mtime
            except OSError:
                pass

        decay_heat(state, cfg, dt, presses)
        if cfg["effect"] == "reactive" and not reader.available and not warned:
            warned = True
            sys.stderr.write(
                "kbdlight: no readable keyboard device; the reactive effect needs "
                "input access (see install.sh)\n"
            )
        backend.set(frame_value(cfg, now - start, state))
        time.sleep(FRAME)


# ------------------------------------------------------------------ gui


def run_gui():
    import gi

    gi.require_version("Gtk", "4.0")
    from gi.repository import GLib, Gtk

    def systemctl(*args):
        return subprocess.run(
            ["systemctl", "--user", *args],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            check=False,
        )

    class Window(Gtk.ApplicationWindow):
        def __init__(self, app):
            super().__init__(application=app, title="Keyboard Backlight")
            self.set_default_size(490, 580)
            self.cfg = load_config()
            self._pending = None

            header = Gtk.HeaderBar()
            self.set_titlebar(header)

            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
            box.set_margin_top(20)
            box.set_margin_bottom(18)
            box.set_margin_start(20)
            box.set_margin_end(20)
            self.set_child(box)

            grid = Gtk.Grid(row_spacing=12, column_spacing=18)
            box.append(grid)

            self.effect = Gtk.DropDown.new_from_strings([e.capitalize() for e in EFFECTS])
            self.effect.set_selected(EFFECTS.index(self.cfg["effect"]))
            self.effect.connect("notify::selected", self._on_change)
            grid.attach(self._label("Effect"), 0, 0, 1, 1)
            grid.attach(self.effect, 1, 0, 1, 1)

            self.speed = self._scale(self.cfg["speed"], 0.2, 3.0, 0.1, 1)
            self.speed.connect("value-changed", self._on_change)
            grid.attach(self._label("Speed"), 0, 1, 1, 1)
            grid.attach(self.speed, 1, 1, 1, 1)

            self.maximum = self._scale(self.cfg["max"], 10, 100, 1, 0)
            self.maximum.connect("value-changed", self._on_change)
            grid.attach(self._label("Brightness %"), 0, 2, 1, 1)
            grid.attach(self.maximum, 1, 2, 1, 1)

            self.minimum = self._scale(self.cfg["min"], 0, 100, 1, 0)
            self.minimum.connect("value-changed", self._on_change)
            grid.attach(self._label("Floor %"), 0, 3, 1, 1)
            grid.attach(self.minimum, 1, 3, 1, 1)

            self.gain = self._scale(self.cfg["gain"], 0.2, 3.0, 0.1, 1)
            self.gain.connect("value-changed", self._on_change)
            grid.attach(self._label("Key sensitivity"), 0, 4, 1, 1)
            grid.attach(self.gain, 1, 4, 1, 1)

            self.fade = self._scale(self.cfg["fade"], 0.1, 5.0, 0.1, 1)
            self.fade.connect("value-changed", self._on_change)
            grid.attach(self._label("Reactive fade (s)"), 0, 5, 1, 1)
            grid.attach(self.fade, 1, 5, 1, 1)

            self.delay = self._scale(self.cfg["delay"], 0.0, 5.0, 0.1, 1)
            self.delay.connect("value-changed", self._on_change)
            grid.attach(self._label("Reactive hold (s)"), 0, 6, 1, 1)
            grid.attach(self.delay, 1, 6, 1, 1)

            box.append(Gtk.Separator())

            self.keys = Gtk.Switch()
            self.keys.set_active(self.cfg["brightness_keys"])
            self.keys.connect("notify::active", self._on_change)
            box.append(self._switch_row("Brightness keys control animation", self.keys))

            self.service = Gtk.Switch()
            self.service.set_active(self.cfg["enabled"])
            self.service.connect("notify::active", self._on_service_toggle)
            box.append(self._switch_row("Animate in background", self.service, "Runs " + UNIT + " at login"))

            self.status = Gtk.Label(label="", xalign=0)
            self.status.add_css_class("dim-label")
            self.status.add_css_class("caption")
            box.append(self.status)

            self.keynote = Gtk.Label(label="", xalign=0, wrap=True)
            self.keynote.add_css_class("caption")
            box.append(self.keynote)

            footer = Gtk.Label(
                label="The MacBook backlight is a single white zone, so effects cover "
                "the whole keyboard. Reactive brightens while you type.",
                xalign=0,
                wrap=True,
            )
            footer.add_css_class("dim-label")
            footer.add_css_class("caption")
            box.append(footer)

            self._refresh_status()
            GLib.timeout_add_seconds(2, self._tick)

        def _label(self, text):
            lbl = Gtk.Label(label=text, xalign=0)
            lbl.add_css_class("dim-label")
            return lbl

        def _switch_row(self, title, switch, subtitle=None):
            row = Gtk.Box(spacing=10)
            text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            text.append(self._label(title))
            if subtitle:
                note = Gtk.Label(label=subtitle, xalign=0)
                note.add_css_class("dim-label")
                note.add_css_class("caption")
                text.append(note)
            row.append(text)
            spacer = Gtk.Box()
            spacer.set_hexpand(True)
            row.append(spacer)
            switch.set_valign(Gtk.Align.CENTER)
            row.append(switch)
            return row

        def _scale(self, value, lo, hi, step, digits):
            adj = Gtk.Adjustment(value=value, lower=lo, upper=hi, step_increment=step, page_increment=step * 5)
            scale = Gtk.Scale(
                adjustment=adj,
                digits=digits,
                draw_value=True,
                value_pos=Gtk.PositionType.RIGHT,
                hexpand=True,
            )
            scale.set_size_request(220, -1)
            return scale

        def _collect(self):
            self.cfg.update(
                effect=EFFECTS[self.effect.get_selected()],
                speed=round(self.speed.get_value(), 2),
                max=int(self.maximum.get_value()),
                min=int(self.minimum.get_value()),
                gain=round(self.gain.get_value(), 2),
                fade=round(self.fade.get_value(), 2),
                delay=round(self.delay.get_value(), 2),
                brightness_keys=self.keys.get_active(),
                enabled=self.service.get_active(),
            )
            return self.cfg

        def _on_change(self, *_):
            if self._pending:
                GLib.source_remove(self._pending)
            self._pending = GLib.timeout_add(120, self._commit)

        def _commit(self):
            self._pending = None
            cfg = self._collect()
            save_config(cfg)
            if cfg["enabled"]:
                systemctl("start", UNIT)
            return False

        def _on_service_toggle(self, *_):
            if self.service.get_active():
                systemctl("enable", "--now", UNIT)
            else:
                systemctl("disable", "--now", UNIT)
                Backend().set(0)
            self._commit()
            self._refresh_status()

        def _refresh_status(self):
            state = systemctl("is-active", UNIT).stdout.strip() or "unknown"
            if state == "active":
                self.status.set_text("Service: running")
            elif systemctl("is-enabled", UNIT).stdout.strip() == "not-found":
                self.status.set_text("Service not installed - run ./install.sh")
            else:
                self.status.set_text(f"Service: {state}")
            ok, detail = probe_keys()
            if ok:
                self.keynote.set_text(f"Key reader: ready ({detail})")
                self.keynote.remove_css_class("error")
            else:
                self.keynote.set_text(
                    "Key reader: no access to /dev/input - reactive needs the input "
                    "udev rule from install.sh"
                )
                self.keynote.add_css_class("error")

        def _tick(self):
            self._refresh_status()
            return True

        def do_close_request(self):
            self._collect()
            save_config(self.cfg)
            return False

    app = Gtk.Application(application_id="io.github.kbdlight")

    def on_activate(application):
        win = application.get_active_window() or Window(application)
        win.present()

    app.connect("activate", on_activate)
    return app.run([sys.argv[0]])


# ------------------------------------------------------------------ cli


def main():
    args = sys.argv[1:]
    if "--daemon" in args:
        return run_daemon()
    if "--set" in args:
        cfg = load_config()
        for item in args[args.index("--set") + 1:]:
            if "=" not in item:
                break
            key, raw = item.split("=", 1)
            try:
                cfg[key] = coerce(key, raw)
            except KeyError:
                print(f"unknown setting: {key}", file=sys.stderr)
                return 2
            except ValueError as exc:
                print(exc, file=sys.stderr)
                return 2
        cfg = load_config() | cfg
        save_config(cfg)
        subprocess.run(["systemctl", "--user", "start", UNIT], check=False)
        return 0
    if "--get" in args:
        key = args[args.index("--get") + 1]
        cfg = load_config()
        if key not in cfg:
            print(f"unknown setting: {key}", file=sys.stderr)
            return 2
        value = cfg[key]
        print(("true" if value else "false") if isinstance(value, bool) else value)
        return 0
    if "--json" in args:
        print(json.dumps(load_config()))
        return 0
    if "--effect" in args:
        name = args[args.index("--effect") + 1].lower()
        cfg = load_config()
        try:
            cfg["effect"] = coerce("effect", name)
        except ValueError as exc:
            print(exc, file=sys.stderr)
            return 2
        save_config(cfg)
        subprocess.run(["systemctl", "--user", "start", UNIT], check=False)
        return 0
    if "--status" in args:
        cfg = load_config()
        backend = Backend()
        ok, detail = probe_keys()
        print(f"config:  {CONFIG}")
        print(json.dumps(cfg, indent=2))
        print(f"led:     {backend.path or 'not found'}")
        print(f"write:   {'direct' if backend.direct else 'via brightnessctl'}")
        print(f"keys:    {detail if ok else 'no access (' + detail + ')'}")
        print(f"unit:    {subprocess.run(['systemctl','--user','is-active',UNIT], capture_output=True, text=True).stdout.strip()}")
        return 0
    return run_gui()


if __name__ == "__main__":
    sys.exit(main())
