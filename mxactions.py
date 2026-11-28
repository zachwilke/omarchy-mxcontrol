# Copyright (C) 2026 Zach Wilke
# SPDX-License-Identifier: GPL-2.0-or-later
"""Device-scoped HID++ actions. No Solaar rule-file or Hyprland config edits.

Solaar supplies HID++ transport/control APIs. Independent read handles receive
notifications without consuming replies on mxctl's command handles.
"""
from __future__ import annotations

import json
import os
import queue
import re
import select
import shutil
import socket
import struct
import subprocess
import threading
import time
from urllib.parse import urlsplit

DIRECTIONS = ("click", "up", "down", "left", "right")
MODIFIERS = {"CTRL": "CTRL", "CONTROL": "CTRL", "ALT": "ALT", "SHIFT": "SHIFT", "SUPER": "SUPER", "META": "SUPER"}
MAX_BINDINGS = 128
MAX_STEPS = 16
MENU_VERBS = ("toggle", "summon", "close")
ROUTE_RE = re.compile(r"[A-Za-z0-9_.-]{1,80}")

# Built-in actions. Each entry is (omarchy arguments, UI label). Arbitrary
# shell commands are deliberately not accepted: the store is user data, but
# this keeps a crafted action from turning into command execution.
OMARCHY_COMMANDS = {
    "nightlight-toggle": (["toggle", "nightlight"], "Toggle night light"),
    "idle-toggle": (["toggle", "idle"], "Toggle idle / stay awake"),
    "idle-stay-awake": (["toggle", "idle", "stay-awake"], "Stay awake"),
    "bar-toggle": (["toggle", "bar"], "Toggle the bar"),
    "fullscreen-desktop-toggle": (["toggle", "fullscreen", "desktop"], "Toggle full-screen desktop"),
    "animations-toggle": (["toggle", "animations"], "Toggle animations"),
    "notifications-silence": (["toggle", "notification", "silencing"], "Toggle do not disturb"),
    "screensaver-toggle": (["toggle", "screensaver"], "Toggle screensaver"),
    "suspend-toggle": (["toggle", "suspend"], "Toggle suspend"),
    "theme-sync-toggle": (["toggle", "theme", "sync"], "Toggle theme sync"),
    "screenshot-region": (["capture", "screenshot", "region"], "Screenshot: region"),
    "screenshot-smart": (["capture", "screenshot", "smart"], "Screenshot: smart"),
    "screenshot-window": (["capture", "screenshot", "windows"], "Screenshot: window"),
    "screenshot-fullscreen": (["capture", "screenshot", "fullscreen"], "Screenshot: full screen"),
    "screenshot-scroll": (["capture", "screenshot", "scroll"], "Screenshot: scrolling"),
    "ocr-text": (["capture", "text"], "Copy text from screen (OCR)"),
    "qr-scan": (["capture", "qr"], "Scan a QR code"),
    "screenrecord-start": (["capture", "screenrecording", "--fullscreen"], "Start screen recording"),
    "screenrecord-stop": (["capture", "screenrecording", "--stop-recording"], "Stop screen recording"),
    "clipboard": (["menu", "clipboard"], "Open the clipboard"),
    "emoji": (["menu", "emoji"], "Open the emoji picker"),
    "keybindings": (["menu", "keybindings"], "Open keybindings"),
    "lock": (["system", "lock"], "Lock the system"),
    "logout": (["system", "logout"], "Log out"),
    "reboot": (["system", "reboot"], "Reboot"),
    "shutdown": (["system", "shutdown"], "Shut down"),
}

LAUNCH_TARGETS = {
    "browser": (["launch", "browser"], "Default browser"),
    "terminal": (["launch", "terminal"], "Terminal"),
    "files": (["launch", "files"], "Files"),
    "editor": (["launch", "editor"], "Editor"),
    "spotify": (["launch", "spotify"], "Spotify"),
    "signal": (["launch", "signal"], "Signal"),
    "1password": (["launch", "1password"], "1Password"),
    "discord-community": (["launch", "discord", "community"], "Discord community"),
    "manual": (["launch", "manual"], "Omarchy manual"),
    "about": (["launch", "about"], "System info"),
    "screensaver": (["launch", "screensaver"], "Screensaver"),
    "webapp": (["launch", "webapp"], "Web app"),
}

MENU_ROUTES = ("root", "system", "theme", "keybindings", "region", "about")


def action_options():
    """Options for the action editor; served with the status snapshot."""
    return {
        "commands": [{"value": key, "label": label} for key, (_, label) in OMARCHY_COMMANDS.items()],
        "launchers": [{"value": key, "label": label} for key, (_, label) in LAUNCH_TARGETS.items()],
        "menuRoutes": list(MENU_ROUTES),
    }


def menu_route(value):
    route = str(value or "root").strip()
    if not ROUTE_RE.fullmatch(route):
        raise ValueError("Use a menu route such as root or system")
    return route


def menu_step(verb, route="root"):
    verb = str(verb or "toggle").strip().lower()
    if verb not in MENU_VERBS:
        raise ValueError("Choose toggle, summon, or close")
    return {"type": "menu", "verb": verb, "route": "" if verb == "close" else menu_route(route)}


def command_step(value):
    command_id = str(value or "").strip()
    if command_id not in OMARCHY_COMMANDS:
        raise ValueError("Choose a supported Omarchy command")
    return {"type": "command", "command": command_id}


def launch_step(target, url=""):
    key = str(target or "").strip()
    if key not in LAUNCH_TARGETS:
        raise ValueError("Choose a supported launcher")
    value = str(url or "").strip()
    if key == "webapp":
        parsed = urlsplit(value)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ValueError("Enter an http(s) URL for the web app")
    else:
        value = ""
    return {"type": "launch", "target": key, "url": value}


def validate_step(raw):
    if not isinstance(raw, dict):
        raise ValueError("Invalid action step")
    kind = raw.get("type")
    if kind == "shortcut":
        return {"type": "shortcut", "shortcut": shortcut(raw.get("shortcut", ""))}
    if kind == "menu":
        return menu_step(raw.get("verb"), raw.get("route", "root"))
    if kind == "command":
        return command_step(raw.get("command"))
    if kind == "launch":
        return launch_step(raw.get("target"), raw.get("url", ""))
    raise ValueError("Unknown action step")


def parse_step_line(line):
    text = line.strip()
    if not text or text.startswith("#"):
        return None
    head, _, rest = text.partition(" ")
    kind = head.lower()
    rest = rest.strip()
    if kind == "shortcut":
        return {"type": "shortcut", "shortcut": shortcut(rest)}
    if kind == "menu":
        parts = rest.split()
        return menu_step(parts[0] if parts else "toggle", parts[1] if len(parts) > 1 else "root")
    if kind == "command":
        return command_step(rest)
    if kind == "launch":
        target, _, url = rest.partition(" ")
        return launch_step(target, url)
    return {"type": "shortcut", "shortcut": shortcut(text)}


def steps_from_text(value):
    if isinstance(value, list):
        steps = [validate_step(step) for step in value]
    elif isinstance(value, str):
        steps = [step for step in (parse_step_line(line) for line in value.splitlines()) if step]
    else:
        raise ValueError("Action steps must be text or a list")
    if not 1 <= len(steps) <= MAX_STEPS:
        raise ValueError(f"Enter between one and {MAX_STEPS} actions, one per line")
    return steps


def shortcut(text):
    if not isinstance(text, str) or len(text) > 100:
        raise ValueError("Enter a shortcut such as CTRL+C")
    parts = [p.strip() for p in text.split("+")]
    if not parts or not re.fullmatch(r"[A-Za-z0-9_]{1,40}", parts[-1]):
        raise ValueError("Use a key name such as C, Return, space, or XF86AudioPlay")
    mods = []
    for part in parts[:-1]:
        mod = MODIFIERS.get(part.upper())
        if not mod:
            raise ValueError(f"Unknown modifier: {part}")
        if mod not in mods:
            mods.append(mod)
    key = parts[-1]
    if key.upper() in MODIFIERS:
        raise ValueError("A shortcut needs a key after its modifiers")
    if len(key) == 1:
        key = key.lower()
    return "+".join(mods + [key])


def sequence(value):
    if not isinstance(value, str):
        raise ValueError("Shortcut steps must be text")
    steps = [shortcut(line) for line in value.splitlines() if line.strip()]
    if not 1 <= len(steps) <= 8:
        raise ValueError("Enter between one and eight shortcuts, one per line")
    return "\n".join(steps)


def validate_binding(raw):
    if not isinstance(raw, dict):
        raise ValueError("Invalid action assignment")
    device = str(raw.get("device") or "").strip()
    control = str(raw.get("control") or "")
    if not device or len(device) > 160 or not control.isdigit() or not 0 < int(control) <= 65535:
        raise ValueError("Choose a device and a configurable control")
    app = str(raw.get("app") or "").strip()
    if len(app) > 160 or any(ord(c) < 32 for c in app):
        raise ValueError("Invalid application class")
    mode = str(raw.get("mode", "shortcut"))
    if mode not in ("shortcut", "gesture", "menu", "command", "launch", "sequence"):
        raise ValueError("Choose shortcut, gestures, a menu action, a command, a launcher, or a sequence")
    row = {"device": device, "control": str(int(control)), "app": app, "mode": mode,
           "shortcut": "", "gestures": {}}
    if mode == "shortcut":
        row["shortcut"] = sequence(raw.get("shortcut", ""))
    elif mode == "gesture":
        row["shortcut"] = steps_text(steps_from_text(raw.get("shortcut", "")))
        gestures = raw.get("gestures") or {}
        if not isinstance(gestures, dict):
            raise ValueError("Invalid gestures")
        row["gestures"] = {
            direction: steps_text(steps_from_text(gestures[direction])) if gestures.get(direction) else ""
            for direction in DIRECTIONS[1:]
        }
    elif mode == "menu":
        step = menu_step(raw.get("verb", "toggle"), raw.get("route", "root"))
        row["verb"], row["route"] = step["verb"], step["route"]
    elif mode == "command":
        row["command"] = command_step(raw.get("command"))["command"]
    elif mode == "launch":
        step = launch_step(raw.get("target"), raw.get("url", ""))
        row["target"], row["url"] = step["target"], step["url"]
    elif mode == "sequence":
        row["steps"] = steps_from_text(raw.get("sequence") if raw.get("sequence") is not None else raw.get("steps", ""))
    return row


def steps_text(steps):
    lines = []
    for step in steps:
        kind = step.get("type")
        if kind == "shortcut":
            lines.append(step["shortcut"])
        elif kind == "menu":
            lines.append("menu " + step["verb"] + ((" " + step["route"]) if step.get("route") else ""))
        elif kind == "command":
            lines.append("command " + step["command"])
        elif kind == "launch":
            lines.append("launch " + step["target"] + ((" " + step["url"]) if step.get("url") else ""))
    return "\n".join(lines)


def binding_steps(row, direction):
    """Expand a stored binding into executable steps for one input."""
    mode = row.get("mode", "shortcut")
    # Only gesture mode assigns meaning to movement. A click is the same
    # input as a normal button press for every other mode.
    if direction != "click" and mode != "gesture":
        return []
    if mode == "shortcut":
        return [{"type": "shortcut", "shortcut": value} for value in row.get("shortcut", "").splitlines() if value]
    if mode == "gesture":
        if direction == "click":
            return steps_from_text(row.get("shortcut", ""))
        value = (row.get("gestures") or {}).get(direction, "")
        return steps_from_text(value) if value else []
    if mode == "menu":
        return [menu_step(row.get("verb", "toggle"), row.get("route", "root"))]
    if mode == "command":
        return [{"type": "command", "command": row["command"]}]
    if mode == "launch":
        return [{"type": "launch", "target": row["target"], "url": row.get("url", "")}]
    if mode == "sequence":
        return [validate_step(step) for step in row.get("steps") or []]
    return []


def binding_key(row):
    return row["device"], row["control"], row["app"]


def updated_bindings(rows, raw, delete=False):
    if delete:
        key = (str(raw.get("device", "")), str(raw.get("control", "")), str(raw.get("app", "")))
        # Removing the default restores the hardware control and removes its overrides.
        return [r for r in rows if (r["device"], r["control"]) != key[:2]] if not key[2] else [r for r in rows if binding_key(r) != key]
    row = validate_binding(raw)
    others = [r for r in rows if binding_key(r) != binding_key(row)]
    if row["app"] and not any(r["device"] == row["device"] and r["control"] == row["control"] and not r["app"] for r in others):
        raise ValueError("Save an All apps assignment first, so this control also works outside the selected app")
    if len(others) >= MAX_BINDINGS:
        raise ValueError("Too many action assignments")
    return others + [row]


def resolve_binding(rows, control, app):
    candidates = [r for r in rows if r["control"] == str(control)]
    return next((r for r in candidates if r["app"] and r["app"].casefold() == app.casefold()),
                next((r for r in candidates if not r["app"]), None))


class WakePipe:
    """Pollable, coalescing wakeup; no timers and no blocking writers."""
    def __init__(self):
        self.reader, self.writer = os.pipe2(os.O_CLOEXEC | os.O_NONBLOCK)

    def notify(self):
        try:
            os.write(self.writer, b"x")
        except (BlockingIOError, OSError):
            pass

    def close(self):
        for fd in (self.reader, self.writer):
            if fd is not None:
                os.close(fd)
        self.reader = self.writer = None


class HyprlandIPC:
    """Bounded request/response IPC: no hyprctl processes on the input path."""
    def __init__(self, path=None, timeout=0.35, max_bytes=262144):
        self.path = path
        self.timeout = timeout
        self.max_bytes = max_bytes

    def socket_path(self):
        if self.path is not None:
            return self.path
        signature = os.environ.get("HYPRLAND_INSTANCE_SIGNATURE", "")
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,200}", signature):
            raise RuntimeError("No Hyprland instance is available")
        runtime = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
        return f"{runtime}/hypr/{signature}/.socket.sock"

    def __call__(self, command):
        deadline = time.monotonic() + self.timeout
        chunks = []
        size = 0
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
            connection.settimeout(self.timeout)
            connection.connect(self.socket_path())
            connection.settimeout(max(0.001, deadline - time.monotonic()))
            connection.sendall(command.encode("utf-8"))
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("Hyprland IPC timed out")
                connection.settimeout(remaining)
                chunk = connection.recv(min(65536, self.max_bytes + 1 - size))
                if not chunk:
                    break
                size += len(chunk)
                if size > self.max_bytes:
                    raise RuntimeError("Hyprland IPC reply exceeded the size limit")
                chunks.append(chunk)
        return b"".join(chunks).decode("utf-8")


class HyprlandExecutor:
    def __init__(self, request=None):
        self.request = request or HyprlandIPC()

    def active_window(self):
        data = json.loads(self.request("j/activewindow"))
        address = str(data.get("address") or "")
        if not re.fullmatch(r"0x[0-9a-fA-F]+", address) or int(address, 16) == 0:
            raise RuntimeError("No application window is focused")
        return str(data.get("class") or ""), address

    def send_shortcut(self, value, address, cancel):
        _, current = self.active_window()
        if current != address:
            raise RuntimeError("Action stopped because the focused window changed")
        tokens = shortcut(value).split("+")
        arg = "hl.dsp.send_shortcut({ mods = %s, key = %s, window = %s })" % (
            json.dumps(" ".join(tokens[:-1])), json.dumps(tokens[-1]), json.dumps("address:" + address))
        # A stop can arrive while the focus query is in progress.
        if cancel.is_set():
            return
        result = self.request("/dispatch " + arg)
        if result.strip().lower() not in ("", "ok"):
            raise RuntimeError("Hyprland could not send the shortcut: " + result.strip()[:160])

    def execute(self, steps, address, cancel):
        values = steps.splitlines()
        for index, value in enumerate(values):
            if cancel.is_set():
                return
            self.send_shortcut(value, address, cancel)
            # Spacing is between macro steps, never a per-click rate limit.
            if index + 1 < len(values) and cancel.wait(0.06):
                return

    def run_process(self, argv, label, timeout=2, capture=True):
        try:
            completed = subprocess.run(
                argv,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE if capture else subprocess.DEVNULL,
                stderr=subprocess.PIPE if capture else subprocess.DEVNULL,
                timeout=timeout,
                text=True,
                check=False,
            )
        except FileNotFoundError:
            raise RuntimeError(f"{label} is not available") from None
        except subprocess.TimeoutExpired:
            raise RuntimeError(f"{label} did not respond in time") from None
        except OSError as exc:
            raise RuntimeError(f"{label} could not start: {exc}") from None
        if completed.returncode != 0:
            detail = (completed.stderr or completed.stdout or "").strip().splitlines() if capture else []
            suffix = f": {detail[-1][:160]}" if detail else ""
            raise RuntimeError(f"{label} failed" + suffix)

    def omarchy_argv(self, args):
        command = shutil.which("omarchy")
        if not command:
            raise RuntimeError("omarchy is not available on PATH")
        return [command] + list(args)

    def toggle_menu(self, verb="toggle", route="root"):
        """Toggle the Omarchy app menu.

        The menu is a shell surface, not an application window, so a
        synthetic shortcut aimed at the focused window does not reach the
        compositor's global binding. Use Omarchy's own CLI, which talks to
        omarchy-shell directly. One short-lived process per press is cheap
        and keeps this action independent of the user's keybindings.
        """
        command = shutil.which("omarchy-menu")
        if not command:
            raise RuntimeError("omarchy-menu is not available on PATH")
        verb = str(verb or "toggle")
        argv = [command, "close"] if verb == "close" else [command, verb, menu_route(route)]
        self.run_process(argv, "The Omarchy menu")

    def run_command(self, command_id):
        spec = OMARCHY_COMMANDS.get(str(command_id or ""))
        if not spec:
            raise RuntimeError("That Omarchy command is not supported")
        self.run_process(self.omarchy_argv(spec[0]), "The Omarchy command", timeout=5, capture=False)

    def launch(self, target, url=""):
        spec = LAUNCH_TARGETS.get(str(target or ""))
        if not spec:
            raise RuntimeError("That launcher is not supported")
        argv = list(spec[0])
        if target == "webapp":
            argv.append(launch_step(target, url)["url"])
        self.run_process(self.omarchy_argv(argv), "The launcher", timeout=5, capture=False)

    def run_steps(self, steps, address, cancel):
        for index, step in enumerate(steps):
            if cancel.is_set():
                return
            kind = step.get("type")
            if kind == "shortcut":
                if not address:
                    raise RuntimeError("No application window is focused")
                self.send_shortcut(step["shortcut"], address, cancel)
            elif kind == "menu":
                self.toggle_menu(step.get("verb", "toggle"), step.get("route", "root"))
            elif kind == "command":
                self.run_command(step.get("command"))
            elif kind == "launch":
                self.launch(step.get("target"), step.get("url", ""))
            else:
                raise RuntimeError("Unknown action step")
            if index + 1 < len(steps) and cancel.wait(0.06):
                return


class GestureTracker:
    """REPROG_CONTROLS_V4 packets, modeled after Solaar RawXYProcessing."""
    def __init__(self, controls, threshold=120, ignore_first=False):
        self.controls = set(map(int, controls))
        self.threshold = threshold
        self.ignore_first = ignore_first
        self.down = {}

    def feed(self, address, data):
        events = []
        if address == 0 and len(data) >= 8:
            pressed = set(struct.unpack("!HHHH", data[:8])) & self.controls
            for key in list(self.down):
                if key not in pressed:
                    dx, dy, _ = self.down.pop(key)
                    direction = "click"
                    if max(abs(dx), abs(dy)) >= self.threshold:
                        direction = ("right" if dx > 0 else "left") if abs(dx) >= abs(dy) else ("down" if dy > 0 else "up")
                    events.append((key, direction))
            for key in pressed - self.down.keys():
                self.down[key] = [0, 0, self.ignore_first]
        elif address == 0x10 and len(data) >= 4:
            dx, dy = struct.unpack("!hh", data[:4])
            # Ambiguous chords do not attribute movement to several buttons.
            if len(self.down) == 1:
                value = next(iter(self.down.values()))
                if value[2]:
                    value[2] = False
                else:
                    value[0] += dx
                    value[1] += dy
        return events


class DeviceSession:
    def __init__(self, base, device, rows, report, executor=None):
        from logitech_receiver.hidpp20 import MappingFlag, KeyFlag
        from logitech_receiver.hidpp20_constants import SupportedFeature
        self.base, self.device, self.rows, self.report = base, device, rows, report
        self.executor = executor or HyprlandExecutor()
        self.stop_event = threading.Event()
        self.work = queue.Queue(8)
        self.saved = []
        self.threads = []
        self.fd = None
        self.wakeup = None
        self.feature = device.features[SupportedFeature.REPROG_CONTROLS_V4]
        if self.feature is False or self.feature is None:
            raise ValueError("This device does not support HID++ button actions")
        controls = {int(r["control"]) for r in rows}
        keys = {int(k.key): k for k in device.keys if int(k.key) in controls}
        if set(keys) != controls:
            raise ValueError("An assigned control is unavailable on this device")
        # Validate all controls before the first write. Refuse to take over
        # controls already owned by Solaar's gesture/sliding/rule processing.
        for cid, key in keys.items():
            if KeyFlag.DIVERTABLE not in key.flags or KeyFlag.VIRTUAL in key.flags:
                raise ValueError("This control cannot run software actions")
            gesture = any(r["control"] == str(cid) and r["mode"] == "gesture" for r in rows)
            if gesture and KeyFlag.RAW_XY not in key.flags:
                raise ValueError("This control does not support directional gestures")
            key._getCidReporting()
            flags = key.mapping_flags
            if MappingFlag.DIVERTED in flags or MappingFlag.PERSISTENTLY_DIVERTED in flags or MappingFlag.RAW_XY_DIVERTED in flags:
                raise ValueError("Set this control's Solaar rule handling to Regular before assigning an action")
        path = device.path or getattr(device.receiver, "path", None)
        self.fd = base.open_path(path)
        if self.fd is None:
            raise RuntimeError("Cannot open the device's action listener")
        try:
            os.set_blocking(self.fd, False)
            self.wakeup = WakePipe()
            self.tracker = GestureTracker(controls, ignore_first=device.features.get_feature_version(SupportedFeature.REPROG_CONTROLS_V4) >= 5)
            for cid, key in keys.items():
                gesture = any(r["control"] == str(cid) and r["mode"] == "gesture" for r in rows)
                self.saved.append((key, gesture))  # include a partially written key
                key.set_diverted(True)
                if gesture:
                    key.set_rawXY_reporting(True)
                key._getCidReporting()
                if MappingFlag.DIVERTED not in key.mapping_flags or (gesture and MappingFlag.RAW_XY_DIVERTED not in key.mapping_flags):
                    raise RuntimeError("Device did not enable the requested action mode")
            for fn in (self.listen, self.perform):
                thread = threading.Thread(target=fn, daemon=True, name="mx-actions")
                thread.start()
                self.threads.append(thread)
        except BaseException:
            self.close()
            raise

    def restore(self):
        # Only the helper/main thread may issue HID++ configuration commands.
        # A listener error wakes it; it must not use the shared command handle.
        from logitech_receiver.hidpp20 import MappingFlag
        for key, gesture in self.saved[:]:
            try:
                if gesture:
                    key.set_rawXY_reporting(False)
                key.set_diverted(False)
                key._getCidReporting()
                if MappingFlag.DIVERTED in key.mapping_flags or (gesture and MappingFlag.RAW_XY_DIVERTED in key.mapping_flags):
                    raise RuntimeError("Device did not restore regular input")
                self.saved.remove((key, gesture))
            except Exception as exc:
                self.report("Could not restore input; reconnect the device: " + str(exc))

    def request_stop(self):
        self.stop_event.set()
        if self.wakeup:
            self.wakeup.notify()
        try:
            self.work.put_nowait(None)
        except queue.Full:
            pass  # a busy worker sees stop_event before processing its next item

    def listen(self):
        try:
            while not self.stop_event.is_set():
                ready, _, _ = select.select([self.fd, self.wakeup.reader], [], [])
                if self.stop_event.is_set():
                    return
                if self.fd not in ready:
                    continue
                try:
                    data = os.read(self.fd, 64)
                except BlockingIOError:
                    continue
                if not data:
                    raise OSError("Device disconnected")
                # Read the standard HID++ report ourselves: Solaar base.read
                # closes failed handles internally, which would leave us with
                # a stale fd that could later close an unrelated resource.
                if len(data) < 4 or data[0] not in (0x10, 0x11, 0x21):
                    continue
                if data[1] != self.device.number or data[2] != self.feature:
                    continue
                for cid, direction in self.tracker.feed(data[3], data[4:]):
                    try:
                        self.work.put_nowait((cid, direction, time.monotonic()))
                    except queue.Full:
                        self.report("Action queue is full; repeated input was dropped")
        except Exception as exc:
            self.request_stop()
            self.report("Action listener stopped: " + str(exc))

    def perform(self):
        while not self.stop_event.is_set():
            item = self.work.get()
            if item is None or self.stop_event.is_set():
                return
            cid, direction, created = item
            if time.monotonic() - created > 1:
                continue  # never replay stale input after slow commands
            try:
                try:
                    app, address = self.executor.active_window()
                except Exception:
                    # The Omarchy menu and built-in actions are global, so
                    # they must also work from the desktop where no
                    # application window is focused.
                    app, address = "", ""
                row = resolve_binding(self.rows, cid, app)
                if row:
                    steps = binding_steps(row, direction)
                    if steps:
                        self.executor.run_steps(steps, address, self.stop_event)
                        self.report("")
            except Exception as exc:
                self.report(str(exc))

    def verify(self):
        from logitech_receiver.hidpp20 import MappingFlag
        for key, gesture in self.saved:
            key._getCidReporting()
            if MappingFlag.DIVERTED not in key.mapping_flags or (gesture and MappingFlag.RAW_XY_DIVERTED not in key.mapping_flags):
                self.request_stop()
                return

    def close(self):
        self.request_stop()
        # Reader is interrupted by a pipe; executor requests have a total
        # deadline. Join before releasing descriptors or touching device flags.
        for thread in self.threads:
            thread.join()
        self.restore()
        if self.fd is not None:
            self.base.close(self.fd)
            self.fd = None
        if self.wakeup:
            self.wakeup.close()
            self.wakeup = None


class ActionRuntime:
    def __init__(self, base, identity, factory=DeviceSession, clock=time.monotonic, online=None):
        self.base, self.identity, self.factory = base, identity, factory
        self.sessions = {}
        self.error = ""
        self.bindings = []
        self.clock = clock
        self.retries = {}
        self.online = online or (lambda device: bool(getattr(device, "online", False)))
        self.wakeup = WakePipe()

    def report(self, message):
        message = str(message)[:300]
        if self.error != message or message.startswith("Action listener stopped:"):
            self.error = message
            self.wakeup.notify()

    def retry_later(self, did):
        _, previous = self.retries.get(did, (0, 0.5))
        delay = min(60.0, previous * 2)
        self.retries[did] = (self.clock() + delay, delay)

    def wait_timeout(self, maximum):
        pending = [at - self.clock() for did, (at, _) in self.retries.items()
                   if did not in self.sessions]
        return max(0.0, min([maximum] + pending))

    def sync(self, devices, rows):
        if rows != self.bindings:
            self.retries.clear()
        self.bindings = rows
        desired = {self.identity(d): d for d in devices if self.online(d)}
        grouped = {did: [r for r in rows if r["device"] == did] for did in desired}
        self.retries = {did: retry for did, retry in self.retries.items() if grouped.get(did)}
        for did in list(self.sessions):
            old_dev, old_rows, session = self.sessions[did]
            if desired.get(did) is not old_dev or grouped.get(did) != old_rows or session.stop_event.is_set():
                if session.stop_event.is_set() and grouped.get(did):
                    self.retry_later(did)
                session.close()
                del self.sessions[did]
        for did, dev in desired.items():
            if did not in self.sessions and grouped[did]:
                retry_at, _ = self.retries.get(did, (0, 0.5))
                if self.clock() < retry_at:
                    continue
                try:
                    session = self.factory(self.base, dev, grouped[did], self.report)
                    self.sessions[did] = (dev, grouped[did], session)
                except Exception as exc:
                    self.retry_later(did)
                    self.report(str(exc))

    def pause(self, device_id):
        existing = self.sessions.pop(device_id, None)
        if existing:
            existing[2].close()

    def close(self):
        for _, _, session in self.sessions.values():
            session.close()
        self.sessions = {}

    def shutdown(self):
        self.close()
        self.wakeup.close()

    def check(self, devices):
        for did, (_, _, session) in list(self.sessions.items()):
            try:
                if session.stop_event.is_set():
                    continue
                session.verify()
                if not session.stop_event.is_set():
                    self.retries.pop(did, None)
            except Exception as exc:
                self.report(str(exc))
                session.request_stop()
        self.sync(devices, self.bindings)

    def status(self):
        return {"activeDevices": [did for did, (_, _, s) in self.sessions.items() if not s.stop_event.is_set()], "error": self.error, "available": bool(os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"))}
