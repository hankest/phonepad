#!/usr/bin/env python3
"""Phonepad: see your iPhone's screen on Linux and use it with your mouse and keyboard.

The picture comes from UxPlay (AirPlay mirroring), which sends the video here over a local port.
For control, this computer acts as a Bluetooth mouse and keyboard: a "HID over GATT" service
registered with BlueZ. Nothing is installed on the phone.

    phonepad.py [--screen 390x844]    size of the phone's screen in points, for aiming
    phonepad.py --test                self-check, needs neither Bluetooth nor a phone
"""
import argparse
import math
import os
import re
import signal
import socket
import struct
import subprocess
import sys
import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Gst", "1.0")
gi.require_version("GstApp", "1.0")
from gi.repository import Gdk, Gio, GLib, Gst, GstApp, Gtk  # noqa: E402, F401  (GstApp adds pull_sample)

APP = "io.github.hankest.phonepad"
BLUEZ, ROOT = "org.bluez", "/io/github/hankest/phonepad"
MOUSE, KEYS, HOME, SPOT = 1, 2, 3, 4    # report ids

REPORT_MAP = bytes.fromhex(
    # mouse: 5 buttons, 16 bit x/y, wheel
    "05010902a1010901a100" "8501" "05091901290515002501950575018102" "950175038103"
    "05010930093116018026ff7f751095028106" "0938" "1581257f750895018106" "c0c0"
    # keyboard: modifiers, reserved byte, six keys; five LEDs back
    "05010906a101" "8502" "050719e029e71500250175019508" "8102" "950175088103"
    "05081901290595057501" "9102" "950175039103" "0507190029731500257395067508" "8100" "c0"
    # consumer control: one bit, Menu, which is the iPhone's Home button (it ignores AC Home)
    "050c0901a101" "8503" "0940150025017501950181029507" "8103" "c0"
    # a second mouse that says where to go, not how far: 5 buttons, 16 bit x/y from 0 to SPAN
    "05010902a1010901a100" "8504" "05091901290515002501950575018102" "950175038103"
    "050109300931150026ff7f751095028102" "c0c0")
SPAN = 32767

# evdev-style hardware keycodes (as in the X/Wayland keycode minus 8) -> HID usages, so the
# phone's own keyboard layout decides what a key means
HID = dict(zip([30, 48, 46, 32, 18, 33, 34, 35, 23, 36, 37, 38, 50, 49, 24, 25, 16, 19, 31, 20, 22, 47, 17, 45, 21, 44],
               range(4, 30)))                                       # a-z
HID.update(zip(range(2, 12), range(30, 40)))                        # 1-0
HID.update({28: 40, 1: 41, 14: 42, 15: 43, 57: 44, 12: 45, 13: 46, 26: 47, 27: 48, 43: 49, 39: 51, 40: 52, 41: 53,
            51: 54, 52: 55, 53: 56, 58: 57, 86: 100, 106: 79, 105: 80, 108: 81, 103: 82, 102: 74, 107: 77,
            104: 75, 109: 78, 111: 76})
HID.update(zip(range(59, 69), range(58, 68)))                       # F1-F10
MODS = {29: 8, 42: 2, 56: 4, 125: 8, 97: 8, 54: 32, 100: 64, 126: 128}          # Ctrl is Cmd on an iPhone, ...
CTRL, BY_WORD = {29, 97}, {14, 103, 105, 106, 108, 111}         # ... but Option with arrows, backspace and delete


def mouse_report(buttons, dx, dy, wheel):
    c = lambda v, n: max(-n, min(n, int(v)))  # noqa: E731
    return struct.pack("<BhhB", buttons, c(dx, 32767), c(dy, 32767), c(wheel, 127) & 255)


def spot_report(buttons, at, screen):
    return struct.pack("<BHH", buttons, *(round(min(max(a / size, 0), 1) * SPAN) for a, size in zip(at, screen)))


def key_report(down):
    mods = 0
    for k in down:
        mods |= 4 if k in CTRL and BY_WORD & set(down) else MODS.get(k, 0)
    keys = [HID[k] for k in down if k in HID][-6:]
    return bytes([mods, 0] + keys + [0] * (6 - len(keys)))


PLAIN = str.maketrans({"\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"', "\u2013": "-", "\u2014": "-",
                       "\u2026": "...", "\xa0": " ", "\t": " ", "\r": None})


def strokes(text, find):
    """Key reports that type `text`, and the characters that have no key. find(character) gives its
    (keycode, level) pairs in the computer's keyboard layout, which the phone's should match."""
    reports, missing = [], []
    for ch in text.replace("\r\n", "\n").translate(PLAIN):
        if ch == "\n":
            down = [42, 28]             # with Shift, because Enter alone can send a message
        else:
            keys = [(code == 86, level, code) for code, level in find(ch) if code in HID and level < 2]
            if not keys:
                missing.append(ch)
                continue
            _, level, code = min(keys)  # 86 is the extra key next to Shift, which differs most between keyboards
            down = [42, code] if level else [code]
        reports += [key_report(down), key_report([])]
    return reports, missing


XML = """<node>
<interface name="org.freedesktop.DBus.ObjectManager"><method name="GetManagedObjects"><arg type="a{oa{sa{sv}}}" direction="out"/></method></interface>
<interface name="org.bluez.GattCharacteristic1">
 <method name="ReadValue"><arg type="a{sv}" direction="in"/><arg type="ay" direction="out"/></method>
 <method name="WriteValue"><arg type="ay" direction="in"/><arg type="a{sv}" direction="in"/></method>
 <method name="StartNotify"/><method name="StopNotify"/></interface>
<interface name="org.bluez.GattDescriptor1"><method name="ReadValue"><arg type="a{sv}" direction="in"/><arg type="ay" direction="out"/></method></interface>
<interface name="org.bluez.LEAdvertisement1"><method name="Release"/>
 <property name="Type" type="s" access="read"/><property name="ServiceUUIDs" type="as" access="read"/>
 <property name="LocalName" type="s" access="read"/><property name="Appearance" type="q" access="read"/>
 <property name="Discoverable" type="b" access="read"/></interface>
<interface name="org.bluez.Agent1"><method name="Release"/><method name="Cancel"/>
 <method name="RequestConfirmation"><arg type="o" direction="in"/><arg type="u" direction="in"/></method>
 <method name="RequestAuthorization"><arg type="o" direction="in"/></method>
 <method name="AuthorizeService"><arg type="o" direction="in"/><arg type="s" direction="in"/></method></interface>
</node>"""
IFACES = {i.name: i for i in Gio.DBusNodeInfo.new_for_xml(XML).interfaces}
LE = "org.bluez.Bearer.LE1"
CHAR, DESC = "org.bluez.GattCharacteristic1", "org.bluez.GattDescriptor1"
ADVERT = {"Type": GLib.Variant("s", "peripheral"), "ServiceUUIDs": GLib.Variant("as", ["1812"]),
          "LocalName": GLib.Variant("s", "Phonepad"), "Appearance": GLib.Variant("q", 0x03C0),
          "Discoverable": GLib.Variant("b", True)}


def gatt():
    """The HID service: {path: (interface, properties)} and {path: value to read}."""
    tree, values = {f"{ROOT}/hid": ("org.bluez.GattService1", {
        "UUID": GLib.Variant("s", "1812"), "Primary": GLib.Variant("b", True)})}, {}

    def add(path, iface, uuid, parent, flags, value):
        tree[path] = (iface, {"UUID": GLib.Variant("s", uuid), "Flags": GLib.Variant("as", flags),
                              "Service" if iface == CHAR else "Characteristic": GLib.Variant("o", parent)})
        values[path] = value
    read, put = ["encrypt-read"], "write-without-response"
    for name, uuid, flags, value, ref in (
            ("info", "2a4a", read, b"\x11\x01\0\x03", None),                # HID 1.11, may wake, connectable
            ("map", "2a4b", read, REPORT_MAP, None),
            ("control", "2a4c", [put], b"", None),
            ("mode", "2a4e", ["read", put], b"\1", None),                    # report protocol
            ("mouse", "2a4d", read + ["notify"], bytes(6), (MOUSE, 1)),
            ("keys", "2a4d", read + ["notify"], bytes(8), (KEYS, 1)),
            ("home", "2a4d", read + ["notify"], bytes(1), (HOME, 1)),
            ("leds", "2a4d", read + ["encrypt-write", put], b"\0", (KEYS, 2)),
            ("spot", "2a4d", read + ["notify"], bytes(5), (SPOT, 1))):
        add(f"{ROOT}/hid/{name}", CHAR, uuid, f"{ROOT}/hid", flags, value)
        if ref:
            add(f"{ROOT}/hid/{name}/ref", DESC, "2908", f"{ROOT}/hid/{name}", read, bytes(ref))
    return tree, values


# iOS ends a touch when the exact mouse (SPOT) moves during it, so drags use the ordinary one, which
# iOS speeds up. Measured on an iPhone 13 (iOS 26.6) from the mirrored picture: a report of v counts,
# one every TICK ms, moves v * gain(v) points, where iOS first rounds the speed v down to a whole number.
# shortcut: drags only fit AssistiveTouch's default tracking speed, measure again to support others
TICK, SLOW, FASTER, BEND, TOP_SPEED = 11, 0.2284, 0.04532, 0.000032, 28
SETTLE = 100_000    # microseconds between a jump and a press, or the touch starts on the way there


def gain(v):
    v = int(v)
    return SLOW + FASTER * v + BEND * v * v


def step(at, to, screen):
    """One report from `at` towards `to` (points): (dx, dy, where iOS will have the pointer)."""
    ex, ey = to[0] - at[0], to[1] - at[1]
    far = math.hypot(ex, ey)
    if far < .3:
        return 0, 0, at
    v = min(TOP_SPEED, (-SLOW + math.sqrt(SLOW * SLOW + 4 * FASTER * far)) / (2 * FASTER))
    dx, dy = round(v * ex / far), round(v * ey / far)
    if not dx and not dy:
        return 0, 0, at
    g = gain(math.hypot(dx, dy))
    return dx, dy, tuple(min(max(a + d * g, 0), size) for a, d, size in zip(at, (dx, dy), screen))


CSS = """
window { background: #14161c; color: #eceff6; }
.note { font-size: 15px; }
.side { background: #1e212a; padding: 8px; }
.side button { font-size: 12px; padding: 0; }
"""
TOUCHPAD = 1 / 3    # two-finger scrolling speed, a mouse wheel stays at 1
DEVICE_ID = r"(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}"
DECODERS = "avdec_h264", "openh264dec", "vah264dec"        # whichever the distro ships
SIDE = 72           # width of the strip with the buttons


def fit(width, height, frame):
    """Where a picture of size `frame` lands in a width x height area: (x, y, width, height)."""
    scale = min(width / frame[0], height / frame[1])
    w, h = frame[0] * scale, frame[1] * scale
    return (width - w) / 2, (height - h) / 2, w, h


class Phonepad(Gtk.Application):
    def __init__(self, screen):
        super().__init__(application_id=APP)
        self.screen, self.win = screen, None
        self.buttons, self.keys, self.wheel = 0, [], 0.0
        self.frame = None               # size of the phone's picture, None while it isn't mirroring
        self.there = self.target = (0, 0)       # the phone's pointer and ours, in points
        self.typing, self.pasting = [], False   # key reports still to send, and whether Ctrl+Shift+V is held
        self.moved = 0                  # when the pointer last jumped
        self.todo = []                  # (buttons, position) clicks still to send
        self.ticking = self.drawing = False
        self.pipeline = None
        self.phones = os.path.join(GLib.get_user_data_dir(), "phonepad", "phones")     # ids allowed to mirror
        self.offer, self.offer_click = "", None         # a question on screen, waiting for a click
        self.bus, self.uxplay, self.trouble, self.was_pairable = None, None, "", None
        self.values, self.listening, self.linked, self.old_bluez = {}, set(), set(), True

    def do_activate(self):
        if self.win:
            self.win.present()
            return
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGTERM, self.quit)      # or UxPlay outlives us
        css = Gtk.CssProvider()
        css.load_from_data(CSS.encode())
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self.win = Gtk.ApplicationWindow(application=self, title="Phonepad", default_width=416 + SIDE, default_height=900)
        self.picture = Gtk.Picture(hexpand=True, vexpand=True, content_fit=Gtk.ContentFit.CONTAIN)
        self.note = Gtk.Label(wrap=True, justify=Gtk.Justification.CENTER, width_chars=34, max_width_chars=34)
        self.note.add_css_class("note")
        self.pair = Gtk.Button(label="Pair a new phone", halign=Gtk.Align.CENTER)
        self.pair.connect("clicked", lambda _b: self.start_pairing())
        self.accept = Gtk.Button(halign=Gtk.Align.CENTER, visible=False)
        self.accept.add_css_class("suggested-action")
        self.help = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16, halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
        for w in (self.note, self.pair, self.accept):
            self.help.append(w)
        glass = Gtk.Overlay(child=self.picture, hexpand=True)
        glass.add_overlay(self.help)

        side = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        side.add_css_class("side")
        for text, tip, times in (("Home", "Go to the home screen", 1), ("Apps", "Open the app switcher", 2)):
            b = Gtk.Button(label=text, tooltip_text=tip, focusable=False)
            b.set_size_request(SIDE - 16, 44)
            b.connect("clicked", lambda _b, n=times: self.press_home(n))
            side.append(b)
        row = Gtk.Box()
        row.append(glass)
        row.append(side)
        self.win.set_child(row)

        move = Gtk.EventControllerMotion()
        move.connect("enter", self.on_move)
        move.connect("motion", self.on_move)
        click = Gtk.GestureClick(button=0)
        click.connect("pressed", lambda g, *_: self.on_button(g.get_current_button(), True))
        click.connect("released", lambda g, *_: self.on_button(g.get_current_button(), False))
        scroll = Gtk.EventControllerScroll(flags=Gtk.EventControllerScrollFlags.VERTICAL)
        scroll.connect("scroll", self.on_scroll)
        for c in (move, click, scroll):
            self.picture.add_controller(c)
        keys = self.keyboard = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", lambda _c, _v, code, _s: self.on_key(code - 8, True))
        keys.connect("key-released", lambda _c, _v, code, _s: self.on_key(code - 8, False))
        self.win.add_controller(keys)
        # never leave a key or button held on the phone
        self.win.connect("notify::is-active", lambda *_: self.win.is_active() or self.let_go())
        self.win.present()
        self.start_picture()
        self.start_bluetooth()
        self.show_state()

    def do_shutdown(self):
        if self.pipeline:
            self.pipeline.set_state(Gst.State.NULL)     # or a late frame arrives after Python has gone
        if self.uxplay:
            self.uxplay.terminate()
        if self.was_pairable is not None:
            self.pairable(self.was_pairable)
        Gtk.Application.do_shutdown(self)       # BlueZ drops the service and advert with our connection

    def show_state(self):
        """What to do next, for as long as there is no picture to control."""
        on = bool(self.listening and (self.linked or self.old_bluez))
        steps = []
        if not on:
            steps.append("To control the phone:\nopen Settings, then Bluetooth,\n"
                         f"and tap {GLib.get_host_name()}")
        if not self.frame:
            steps.append("To see it:\nopen Control Center,\nthen Screen Mirroring,\nand pick Phonepad")
        self.note.set_label(self.offer or self.trouble or "\n\n".join(steps))
        self.accept.set_visible(bool(self.offer))
        self.help.set_visible(bool(self.offer or self.trouble or not self.frame))
        self.pair.set_visible(not on and not self.offer and self.bus is not None)

    def ask(self, question, button, then):
        """Put a question in the window. Only a click on the button does anything."""
        if self.offer_click:
            self.accept.disconnect(self.offer_click)

        def clicked(b):
            b.disconnect(self.offer_click)
            self.offer, self.offer_click = "", None
            then()
            self.show_state()
        self.offer, self.offer_click = question, self.accept.connect("clicked", clicked)
        self.accept.set_label(button)
        self.show_state()

    # ---- the picture
    def start_picture(self):
        decoder = next((d for d in DECODERS if Gst.ElementFactory.find(d)), None)
        if not decoder:
            self.trouble = "No H.264 decoder for GStreamer was found, so there is no picture.\nSee the README."
            return
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        self.pipeline = Gst.parse_launch(
            f"udpsrc address=127.0.0.1 port={port} buffer-size=4000000 "
            'caps="application/x-rtp,media=video,clock-rate=90000,encoding-name=H264" '
            f"! rtph264depay ! h264parse ! {decoder} ! videoconvert ! video/x-raw,format=RGBA "
            "! appsink name=out emit-signals=true sync=false max-buffers=1 drop=true")
        self.pipeline.get_by_name("out").connect("new-sample", self.on_frame)
        self.pipeline.set_state(Gst.State.PLAYING)
        self.start_uxplay(port)

    def start_uxplay(self, port):
        """Only phones the user has allowed may mirror; UxPlay names the ones it turns away."""
        try:
            with open(self.phones) as f:
                allowed = re.findall("^" + DEVICE_ID, f.read(), re.M)       # not from the names behind them
        except OSError:
            allowed = []
        try:
            self.uxplay = subprocess.Popen(
                ["uxplay", "-n", "Phonepad", "-nh", "-fps", "60",
                 "-vrtp", f"config-interval=1 ! udpsink host=127.0.0.1 port={port}", "-restrict",
                 *(arg for phone in allowed for arg in ("-allow", phone))],
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace", bufsize=1)
        except OSError:
            self.trouble = "UxPlay isn't installed, so there is no picture.\nSee the README."
            return
        threading.Thread(target=self.watch_uxplay, args=(self.uxplay, port, allowed), daemon=True).start()

    def on_frame(self, sink):
        sample = sink.pull_sample()
        if sample and not self.drawing:         # still drawing the last one: skip this one
            size = sample.get_caps().get_structure(0)
            w, h = size.get_value("width"), size.get_value("height")
            buffer = sample.get_buffer()
            data = GLib.Bytes.new(buffer.extract_dup(0, buffer.get_size()))
            self.drawing = True
            GLib.idle_add(self.draw, Gdk.MemoryTexture.new(w, h, Gdk.MemoryFormat.R8G8B8A8, data, w * 4), (w, h))
        return Gst.FlowReturn.OK

    def draw(self, texture, size):
        self.drawing = False
        self.picture.set_paintable(texture)
        if size != self.frame:
            self.frame = size
            self.show_state()
        return False

    def watch_uxplay(self, uxplay, port, allowed):
        line = ""
        for line in uxplay.stdout:
            asking = re.search(rf"connection request from (.*) \(.*\) with deviceID = ({DEVICE_ID})", line)
            if asking and asking[2] not in allowed:
                GLib.idle_add(self.phone_asks, asking[1][:40], asking[2], port)
            elif re.search(r"Open connections: 0\b", line):
                GLib.idle_add(self.mirroring_ended)
        GLib.idle_add(self.uxplay_stopped, uxplay, line.strip())

    def phone_asks(self, name, phone, port):
        def allow():
            os.makedirs(os.path.dirname(self.phones), mode=0o700, exist_ok=True)
            with open(self.phones, "a") as f:
                f.write(f"{phone} {name}\n")
            old, self.uxplay = self.uxplay, None
            old.terminate()
            old.wait()                  # it has to give up the name Phonepad first
            self.start_uxplay(port)
        self.ask(f"{name} wants to show its screen here.\n\nAfter you allow it,\npick Phonepad on the phone again.", "Allow", allow)
        return False

    def mirroring_ended(self):
        self.frame = None
        self.picture.set_paintable(None)
        self.show_state()
        return False

    def uxplay_stopped(self, uxplay, last_words):
        if uxplay is not self.uxplay:   # replaced on purpose
            return False
        self.trouble = f"UxPlay stopped, so there is no picture.\nIs avahi-daemon running?\n\n{last_words[:200]}"
        return self.mirroring_ended()

    # ---- bluetooth
    def start_bluetooth(self):
        try:
            self.bus = Gio.bus_get_sync(Gio.BusType.SYSTEM)
            known = self.bus.call_sync(BLUEZ, "/", "org.freedesktop.DBus.ObjectManager", "GetManagedObjects",
                                       None, None, 0, 3000, None).unpack()[0]
            self.adapter = next(p for p, i in known.items()
                                if "org.bluez.GattManager1" in i and "org.bluez.LEAdvertisingManager1" in i)
        except (GLib.Error, StopIteration):
            self.bus, self.trouble = None, "No Bluetooth adapter that can act as a mouse was found.\nIs Bluetooth on?"
            return
        self.tree, self.values = gatt()
        self.export(ROOT, "org.freedesktop.DBus.ObjectManager")
        self.export(ROOT + "/advert", "org.bluez.LEAdvertisement1")
        for path, (iface, _) in self.tree.items():
            if iface in IFACES:
                self.export(path, iface)
        # only the low-energy link counts: a phone can also be connected just for audio
        self.linked = {path for path, ifaces in known.items() if ifaces.get(LE, {}).get("Connected")}
        self.old_bluez = not any(LE in ifaces for ifaces in known.values())     # can't tell the two links apart
        self.bus.signal_subscribe(BLUEZ, "org.freedesktop.DBus.Properties", "PropertiesChanged", None, LE, 0, self.on_link)
        self.bluez(self.adapter, "org.bluez.GattManager1.RegisterApplication", GLib.Variant("(oa{sv})", (ROOT, {})))
        self.bluez(self.adapter, "org.bluez.LEAdvertisingManager1.RegisterAdvertisement",
                   GLib.Variant("(oa{sv})", (ROOT + "/advert", {})))

    def start_pairing(self):
        """Let a new phone pair until the app closes. Each one still needs a click here."""
        if self.was_pairable is None:
            self.export(ROOT + "/agent", "org.bluez.Agent1")
            self.bluez("/org/bluez", "org.bluez.AgentManager1.RegisterAgent",
                       GLib.Variant("(os)", (ROOT + "/agent", "DisplayYesNo")))
            self.bluez("/org/bluez", "org.bluez.AgentManager1.RequestDefaultAgent", GLib.Variant("(o)", (ROOT + "/agent",)))
            self.was_pairable = self.bus.call_sync(
                BLUEZ, self.adapter, "org.freedesktop.DBus.Properties", "Get",
                GLib.Variant("(ss)", ("org.bluez.Adapter1", "Pairable")), None, 0, 3000, None).unpack()[0]
            self.pairable(True)
        self.pair.set_label("Waiting for the phone…")

    def pairable(self, on):
        self.bus.call_sync(BLUEZ, self.adapter, "org.freedesktop.DBus.Properties", "Set", GLib.Variant(
            "(ssv)", ("org.bluez.Adapter1", "Pairable", GLib.Variant("b", on))), None, 0, 3000, None)

    def export(self, path, iface):
        self.bus.register_object(path, IFACES[iface], self.on_call, lambda _c, _s, _p, _i, name: ADVERT[name], None)

    def bluez(self, path, method, args):
        iface, name = method.rsplit(".", 1)

        def done(bus, res):
            try:
                bus.call_finish(res)
            except GLib.Error as e:
                self.trouble = f"Bluetooth refused {name}:\n{e.message}"
                self.show_state()
        self.bus.call(BLUEZ, path, iface, name, args, None, 0, -1, None, done)

    def on_link(self, _bus, _sender, path, _iface, _signal, args):
        on = args.unpack()[1].get("Connected")
        self.old_bluez = False
        if on is not None:
            (self.linked.add if on else self.linked.discard)(path)
            self.show_state()

    def on_call(self, _bus, _sender, path, _iface, method, args, call):
        """BlueZ calling us: the phone reads a value, subscribes to one, or wants to pair."""
        if method == "GetManagedObjects":
            return call.return_value(GLib.Variant("(a{oa{sa{sv}}})", ({p: {i: v} for p, (i, v) in self.tree.items()},)))
        if method == "ReadValue":
            return call.return_value(GLib.Variant("(ay)", (self.values[path][args.unpack()[0].get("offset", 0):],)))
        if method in ("RequestConfirmation", "RequestAuthorization"):
            code = f"\nDoes it show {args.unpack()[1]:06d}?" if method == "RequestConfirmation" else ""
            return self.ask("A phone wants to pair." + code, "Yes, pair", lambda: call.return_value(None))
        if method in ("StartNotify", "StopNotify"):
            (self.listening.add if method == "StartNotify" else self.listening.discard)(path)
            self.show_state()
        call.return_value(None)

    def send(self, name, report):
        path = f"{ROOT}/hid/{name}"
        self.values[path] = report
        if path in self.listening:
            self.bus.emit_signal(None, path, "org.freedesktop.DBus.Properties", "PropertiesChanged", GLib.Variant(
                "(sa{sv}as)", (CHAR, {"Value": GLib.Variant("ay", report)}, [])))

    # ---- input
    def turned(self):
        """The phone's screen in points, the way round it is being held."""
        wide = self.frame and self.frame[0] > self.frame[1]
        return self.screen[::-1] if wide else self.screen

    def on_move(self, _c, x, y):
        if not self.frame:
            return
        left, top, w, h = fit(self.picture.get_width(), self.picture.get_height(), self.frame)
        self.target = tuple(min(max(v * size / have, 0), size)
                            for v, size, have in zip((x - left, y - top), self.turned(), (w, h)))
        self.tick_soon()

    def on_button(self, n, down):
        if not self.frame:
            return
        bit = {1: 1, 3: 2, 2: 4}.get(n, 0)
        held = self.todo[-1][0] if self.todo else self.buttons
        self.todo.append((held | bit if down else held & ~bit, self.target))
        self.tick_soon()

    def on_scroll(self, c, _dx, dy):
        self.wheel -= dy * TOUCHPAD if c.get_unit() == Gdk.ScrollUnit.SURFACE else dy
        self.tick_soon()
        return True

    def tick_soon(self):
        if not self.ticking:
            self.ticking = True
            GLib.timeout_add(TICK, self.tick)

    def tick(self):
        """One step towards the mouse. Clicks wait in todo until the pointer has arrived."""
        wheel = int(self.wheel)
        self.wheel -= wheel
        goal, screen, now = self.todo[0][1] if self.todo else self.target, self.turned(), GLib.get_monotonic_time()
        dx = dy = 0
        if self.buttons:
            dx, dy, self.there = step(self.there, goal, screen)
        jump = not self.buttons and goal != self.there
        if jump:
            self.there, self.moved = goal, now
            self.send("spot", spot_report(0, goal, screen))
        elif self.todo and not dx and not dy and (self.buttons or now - self.moved > SETTLE):
            self.buttons = self.todo.pop(0)[0]
            self.send("spot", spot_report(self.buttons, self.there, screen))
        if dx or dy or wheel:
            self.send("mouse", mouse_report(0, dx, dy, wheel))
        self.ticking = bool(dx or dy or jump or self.todo)
        return self.ticking

    def press_home(self, times):
        """Once for the home screen, twice for the app switcher."""
        for i in range(times):
            GLib.timeout_add(1 + i * 200, lambda: self.send("home", b"\1"))
            GLib.timeout_add(71 + i * 200, lambda: self.send("home", b"\0"))

    def on_key(self, code, down):
        if code not in HID and code not in MODS:
            return False
        if code == 47 and (self.pasting or CTRL & set(self.keys) and {42, 54} & set(self.keys)):
            if down and not self.pasting:
                self.win.get_clipboard().read_text_async(None, self.on_clipboard)
            self.pasting = down
            return True
        if down:
            self.typing.clear()         # any key stops a paste
        if down and code not in self.keys:
            self.keys.append(code)
        elif not down and code in self.keys:
            self.keys.remove(code)
        if not self.typing:
            self.send("keys", key_report(self.keys))
        return True

    def on_clipboard(self, clipboard, result):
        try:
            text = clipboard.read_text_finish(result) or ""
        except GLib.Error:              # a picture, or nothing at all
            return
        display, group = self.win.get_display(), self.keyboard.get_group()

        def find(ch):
            keys = display.map_keyval(Gdk.unicode_to_keyval(ord(ch)))[1] or []
            return [(k.keycode - 8, k.level) for k in keys if k.group == group]
        self.type_text(*strokes(text, find))

    def type_text(self, reports, missing):
        if missing:
            self.ask("The phone's keyboard can't type these, so they are left out:\n\n"
                     + " ".join(dict.fromkeys(missing))[:60], "OK", lambda: None)
        if reports and not self.typing:
            self.typing = [key_report([])] + reports        # let go of Ctrl and Shift first
            GLib.timeout_add(TICK, self.type_next)

    def type_next(self):
        if self.typing:
            self.send("keys", self.typing.pop(0))
        return bool(self.typing)

    def let_go(self):
        self.buttons, self.keys, self.todo = 0, [], []
        self.typing, self.pasting = [], False
        self.send("spot", spot_report(0, self.there, self.turned()))
        self.send("keys", key_report([]))


def points(text):
    """"390x844" -> (390, 844), always upright."""
    if not re.fullmatch(r"\d{3,4}x\d{3,4}", text):
        raise argparse.ArgumentTypeError("write it like 390x844")
    return tuple(sorted(map(int, text.split("x"))))


def report_bits(desc):
    """Input bits per report id in a HID descriptor, to check it against the packed reports."""
    i, size, count, rid, depth, bits = 0, 0, 0, 0, 0, {}
    while i < len(desc):
        tag, n = desc[i] & 0xFC, (0, 1, 2, 4)[desc[i] & 3]
        v = int.from_bytes(desc[i + 1:i + 1 + n], "little")
        i += 1 + n
        if tag == 0x74:
            size = v
        elif tag == 0x94:
            count = v
        elif tag == 0x84:
            rid = v
        elif tag == 0x80:
            bits[rid] = bits.get(rid, 0) + size * count
        depth += {0xA0: 1, 0xC0: -1}.get(tag, 0)
    assert depth == 0 and i == len(desc), "descriptor is cut off"
    return bits


def test():
    assert report_bits(REPORT_MAP) == {MOUSE: 8 * len(mouse_report(0, 0, 0, 0)), KEYS: 8 * len(key_report([])), HOME: 8,
                                       SPOT: 8 * len(spot_report(0, (0, 0), (1, 1)))}
    assert mouse_report(1, -2, 300, -1) == b"\x01\xfe\xff\x2c\x01\xff"
    assert spot_report(1, (195, 900), (390, 844)) == b"\x01\x00\x40\xff\x7f"
    assert mouse_report(0, 1e9, 0, 999)[1:3] == b"\xff\x7f"
    assert key_report([42, 30]) == bytes([2, 0, 4, 0, 0, 0, 0, 0])                  # shift + a
    assert key_report([29, 46])[:3] == bytes([8, 0, 6])             # ctrl+c -> cmd+c
    assert key_report([29, 42, 106])[:3] == bytes([6, 0, 79])       # ctrl+shift+right -> option+shift+right
    assert HID[16] == 20 and HID[44] == 29 and HID[11] == 39 and HID[28] == 40      # q, z, 0, enter
    assert len(key_report(list(HID)[:9])) == 8
    assert gain(15.6) == gain(15) < gain(16)
    for goal in ((200, 400), (15, 829), (375, 15), (16, 16.5), (190.2, 700.7)):
        at, n = (15, 15), 0
        while (go := step(at, goal, (390, 844)))[:2] != (0, 0):
            at, n = go[2], n + 1
            assert n < 80, goal
        assert math.dist(at, goal) < .8, (goal, at)
    assert fit(400, 900, (500, 1000)) == (0, 50, 400, 800) and fit(900, 400, (1000, 500)) == (50, 0, 800, 400)
    assert points("844x390") == (390, 844)
    tree, values = gatt()
    us = {"a": [(30, 0)], "A": [(30, 1)], "<": [(86, 0), (51, 1)], "@": [(3, 1)], "'": [(40, 0)], "\u20ac": [(18, 2)]}
    typed, missing = strokes("aA<\u2019\r\n\u20ac\U0001f600", lambda ch: us.get(ch, []))
    assert [(t[0], t[2]) for t in typed[::2]] == [(0, 4), (2, 4), (2, 54), (0, 52), (2, 40)]
    assert missing == ["\u20ac", "\U0001f600"] and not any(map(any, typed[1::2]))
    pad, sent = Phonepad((390, 844)), []
    pad.tick_soon, pad.send, pad.frame = lambda: None, lambda *a: sent.append(a), (390, 844)
    pad.target = (100, 800)
    pad.on_button(1, True)
    pad.target = (100, 300)
    pad.on_button(1, False)
    while pad.tick():
        pass
    kinds = [(name, report[0]) for name, report in sent]
    assert kinds[:2] == [("spot", 0), ("spot", 1)] and kinds[-1] == ("spot", 0)     # jump, press, ..., let go
    assert len(kinds) > 9 and set(kinds[2:-1]) == {("mouse", 0)}                    # no jumps during the drag
    assert sent[0][1][1:] == sent[1][1][1:] and math.dist(pad.there, (100, 300)) < .8
    assert len(tree) == 15 and values[ROOT + "/hid/keys/ref"] == b"\2\1" and all(p in tree for p in values)
    print("ok")


if __name__ == "__main__":
    args = argparse.ArgumentParser(description="See and control your iPhone from Linux.")
    args.add_argument("--screen", type=points, default=(390, 844), metavar="WxH",
                      help="size of the phone's screen in points (default 390x844, iPhone 12 to 14)")
    args.add_argument("--test", action="store_true", help="run the self-check and exit")
    args = args.parse_args()
    if args.test:
        test()
    else:
        Gst.init(None)
        sys.exit(Phonepad(args.screen).run([]))
