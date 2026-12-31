"""DJI RC (RM330) to virtual Xbox controller bridge for Liftoff.

Reads the remote's sticks (read-only, see rm330_reader.py) and feeds them to a
virtual Xbox 360 controller through the ViGEm Bus Driver.

    python bridge.py                  run the bridge only
    python bridge.py --launch-liftoff start Liftoff once ready, close when it closes
    python bridge.py --profile centerzero
    python bridge.py --record         save every stick reading to data/flights for review

Settings, the log and any recordings live in the data folder next to the simrc folder
(or in the folder named by the SIMRC_DATA environment variable).
"""
import argparse
import ctypes
import json
import logging
import logging.handlers
import math
import os
import subprocess
import sys
import threading
import time

from rm330_reader import RM330Reader

HERE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.environ.get("SIMRC_DATA") or os.path.join(os.path.dirname(HERE), "data")
LOG_DIR = os.path.join(DATA_DIR, "logs")
FLIGHT_DIR = os.path.join(DATA_DIR, "flights")
KEEP_RECORDINGS = 15
CONFIG_PATH = os.path.join(DATA_DIR, "config.json")
LIFTOFF_APPID = "410340"
LIFTOFF_EXE = "Liftoff.exe"
STARTUP_GRACE_S = 60      # Liftoff closing sooner than this after starting counts as a failed start

DEFAULT_CONFIG = {
    "profile": "full",
    # Mode 2: left stick = throttle (up/down) and yaw (left/right),
    #         right stick = pitch (up/down) and roll (left/right).
    "axes": {
        "left_h":  {"deadzone": 0.03, "invert": False, "smooth_ms": 0},
        "left_v":  {"deadzone": 0.00, "invert": False, "smooth_ms": 0},
        "right_h": {"deadzone": 0.03, "invert": False, "smooth_ms": 35},
        "right_v": {"deadzone": 0.03, "invert": False, "smooth_ms": 0},
    },
    # Dials become buttons once rolled past this fraction of their travel.
    # Liftoff's flight controls for an Xbox pad: D-pad up/down = camera angle
    # up/down, B = reset drone, LS click = rewind, RB = third-person view,
    # LB = switch flight mode, A = not used in flight.
    "dial_threshold": 0.7,
    "dial_buttons": {
        "left_dial_up": "DPadUp", "left_dial_down": "DPadDown",
        "right_dial_up": "", "right_dial_down": "",
    },
    # A dial direction listed here has two actions: a quick flick (press sent
    # when the dial springs back) and a hold (pressed once held for hold_ms,
    # and kept pressed until the dial is let go).
    "dial_gestures": {
        "right_dial_down": {"flick": "B", "hold": "LS"},
        "right_dial_up": {"flick": "RB", "hold": "LB"},
    },
    "hold_ms": 600,
    "flick_press_ms": 80,
    # Sticks do not quite reach their calibrated ends (measured 98 to 100%),
    # so the output is stretched slightly to make sure full stick = full output.
    "endpoint_scale": 1.03,
    "poll_hz": 200,
    # If the remote stops answering for this long, the controller goes to a
    # safe position: sticks centred and throttle at the bottom.
    "stale_ms": 250,
}

BUTTONS = {
    "A": 0x1000, "B": 0x2000, "X": 0x4000, "Y": 0x8000,
    "LB": 0x0100, "RB": 0x0200, "Back": 0x0020, "Start": 0x0010,
    "DPadUp": 0x0001, "DPadDown": 0x0002, "DPadLeft": 0x0004, "DPadRight": 0x0008,
    "LS": 0x0040, "RS": 0x0080,
}

# What each Xbox button does in Liftoff's standard flight controls for an Xbox pad
# (Liftoff 2.0.2's default Xbox controller profile).
LIFTOFF_ACTIONS = [
    ("Nothing", ""),
    ("Camera angle up", "DPadUp"),
    ("Camera angle down", "DPadDown"),
    ("Reset drone", "B"),
    ("Rewind", "LS"),
    ("Third-person view", "RB"),
    ("Switch flight mode", "LB"),
    ("Field of view up", "DPadRight"),
    ("Field of view down", "DPadLeft"),
    ("Turtle mode", "Y"),
    ("Walk mode", "X"),
    ("Drone sensor data", "RS"),
]
DIAL_KEYS = ("left_dial_down", "left_dial_up", "right_dial_down", "right_dial_up")


class DialGesture:
    """Turns one dial direction into a flick button and a hold button."""

    def __init__(self, flick: str, hold: str, hold_s: float, press_s: float):
        self.flick = BUTTONS.get(flick, 0)
        self.hold = BUTTONS.get(hold, 0)
        self.hold_s, self.press_s = hold_s, press_s
        self.reset()

    def reset(self):
        self.since = None        # when the dial went past the threshold
        self.holding = False
        self.pulse_until = 0.0

    def __call__(self, active: bool, released: bool, now: float) -> int:
        if self.flick and self.flick == self.hold:
            # One action for both: act straight away and keep it pressed while held.
            if active:
                self.holding = True
            elif released:
                self.holding = False
            return self.flick if self.holding else 0
        if self.since is None:
            if active:
                self.since = now
        elif released:
            if not self.holding or not self.hold:
                self.pulse_until = now + self.press_s     # it was a flick
            self.since, self.holding = None, False
        elif now - self.since >= self.hold_s:
            self.holding = True
        out = self.hold if self.holding else 0
        if now < self.pulse_until:
            out |= self.flick
        return out

log = logging.getLogger("bridge")


def load_config() -> dict:
    config = json.loads(json.dumps(DEFAULT_CONFIG))
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH) as handle:
                user = json.load(handle)
            for key, value in user.items():
                if isinstance(value, dict) and isinstance(config.get(key), dict):
                    for sub, subvalue in value.items():
                        if isinstance(subvalue, dict) and isinstance(config[key].get(sub), dict):
                            config[key][sub].update(subvalue)
                        else:
                            config[key][sub] = subvalue
                else:
                    config[key] = value
        except Exception as exc:  # noqa: BLE001
            print(f" config.json could not be read ({exc}); using the defaults.")
    else:
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(CONFIG_PATH, "w") as handle:
            json.dump(config, handle, indent=2)
    return config


def build_gestures(config: dict) -> dict:
    """One DialGesture per dial direction. Directions without a flick/hold entry
    use dial_buttons: that button, pressed while the dial is rolled over."""
    hold_s = config.get("hold_ms", 600) / 1000.0
    press_s = config.get("flick_press_ms", 80) / 1000.0
    out = {}
    for key in DIAL_KEYS:
        g = config.get("dial_gestures", {}).get(key)
        if g:
            out[key] = DialGesture(g.get("flick", ""), g.get("hold", ""), hold_s, press_s)
        else:
            name = config.get("dial_buttons", {}).get(key, "")
            out[key] = DialGesture(name, name, hold_s, press_s)
    return out


def save_config(config: dict):
    tmp = CONFIG_PATH + ".tmp"
    with open(tmp, "w") as handle:
        json.dump(config, handle, indent=2)
    os.replace(tmp, CONFIG_PATH)


def setup_logging():
    os.makedirs(LOG_DIR, exist_ok=True)
    if not log.handlers:
        handler = logging.handlers.RotatingFileHandler(os.path.join(LOG_DIR, "bridge.log"), maxBytes=300_000, backupCount=2)
        handler.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
        log.addHandler(handler)
    log.setLevel(logging.INFO)


def single_instance() -> bool:
    kernel32 = ctypes.windll.kernel32
    kernel32.CreateMutexW(None, False, "Local\\SimRC.Bridge")
    return kernel32.GetLastError() != 183  # ERROR_ALREADY_EXISTS


def liftoff_started_at():
    """Start time (epoch seconds) of the running Liftoff, or None if it isn't running."""
    proc = liftoff_process()
    return proc[1] if proc else None


def liftoff_process():
    """(process id, start time) of the running Liftoff, or None."""
    try:
        out = subprocess.run(
            ["tasklist", "/FI", f"IMAGENAME eq {LIFTOFF_EXE}", "/NH", "/FO", "CSV"],
            capture_output=True, text=True, timeout=10,
            creationflags=subprocess.CREATE_NO_WINDOW).stdout
    except Exception:  # noqa: BLE001
        return None
    for line in out.splitlines():
        parts = [x.strip('"') for x in line.split('","')]
        if len(parts) > 1 and parts[0].lower() == LIFTOFF_EXE.lower():
            pid = int(parts[1])
            return pid, process_start_time(pid) or time.time()
    return None


_k32 = ctypes.WinDLL("kernel32", use_last_error=True)   # own copy: other libraries set argtypes on windll's
_k32.OpenProcess.restype = ctypes.c_void_p
_k32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
_k32.GetProcessTimes.argtypes = [ctypes.c_void_p] + [ctypes.POINTER(ctypes.c_ulonglong)] * 4
_k32.CloseHandle.argtypes = [ctypes.c_void_p]


def process_start_time(pid: int):
    try:
        handle = _k32.OpenProcess(0x1000, False, pid)   # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return None
        try:
            times = [ctypes.c_ulonglong() for _ in range(4)]
            if not _k32.GetProcessTimes(handle, *[ctypes.byref(t) for t in times]):
                return None
            return times[0].value / 1e7 - 11644473600   # FILETIME to epoch
        finally:
            _k32.CloseHandle(handle)
    except Exception:  # noqa: BLE001
        return None


def liftoff_running() -> bool:
    try:
        out = subprocess.run(
            ["tasklist", "/FI", f"IMAGENAME eq {LIFTOFF_EXE}", "/NH", "/FO", "CSV"],
            capture_output=True, text=True, timeout=10,
            creationflags=subprocess.CREATE_NO_WINDOW).stdout
        return LIFTOFF_EXE.lower() in out.lower()
    except Exception:  # noqa: BLE001
        return False


class Shaper:
    """Deadzone, optional smoothing and inversion for one stick axis."""

    def __init__(self, settings: dict):
        self.deadzone = float(settings.get("deadzone", 0.0))
        self.invert = bool(settings.get("invert", False))
        self.tau = float(settings.get("smooth_ms", 0)) / 1000.0
        self._state = None
        self._last = None

    def reset(self):
        self._state = None
        self._last = None

    def __call__(self, value: float, now: float) -> float:
        if self.tau > 0:
            if self._state is None:
                self._state = value
            else:
                alpha = 1.0 - math.exp(-(now - self._last) / self.tau)
                self._state += alpha * (value - self._state)
            self._last = now
            value = self._state
        if self.deadzone > 0:
            size = abs(value)
            if size <= self.deadzone:
                value = 0.0
            else:
                value = math.copysign((size - self.deadzone) / (1.0 - self.deadzone), value)
        return -value if self.invert else value


def to_axis(value: float, scale: float = 1.0) -> int:
    return max(-32768, min(32767, int(round(value * scale * 32767))))


class Bridge:
    def __init__(self, config: dict, profile: str):
        self.config = config
        self.profile = profile
        self.shapers = {name: Shaper(cfg) for name, cfg in config["axes"].items()}
        self.gestures = build_gestures(config)
        self.quiet = False          # True when a window shows the status instead of a console
        self.is_stale = False
        self.liftoff_state = "idle"  # idle, waiting_remote, starting, running, not_found, closed, closed_early
        self.pad = None
        self.reader = None
        self.connected = False
        self.stop = threading.Event()
        self.liftoff_seen = False
        self.liftoff_start_time = 0.0
        self.liftoff_pid = None
        self.launch_requested = 0.0
        self.liftoff_gone = threading.Event()
        self.rate = 0.0
        self.last_values = {}
        self.recorder = None
        self.t0 = time.perf_counter()

    def apply_config(self, config: dict, profile: str = None):
        """Use new settings straight away (called from the window)."""
        self.shapers = {name: Shaper(cfg) for name, cfg in config["axes"].items()}
        self.gestures = build_gestures(config)
        self.config = config
        if profile:
            self.profile = profile

    # --- optional recording -------------------------------------------------
    def start_recording(self):
        os.makedirs(FLIGHT_DIR, exist_ok=True)
        old = sorted(f for f in os.listdir(FLIGHT_DIR) if f.endswith(" flight.csv"))
        for name in old[:max(0, len(old) - (KEEP_RECORDINGS - 1))]:
            try:
                os.remove(os.path.join(FLIGHT_DIR, name))
            except OSError:
                pass
        path = os.path.join(FLIGHT_DIR, time.strftime("%Y-%m-%d %H%M%S") + " flight.csv")
        self.recorder = open(path, "w", buffering=1)  # line by line, so closing the window loses nothing
        self.recorder.write("t,event,raw_yaw,raw_throttle,raw_roll,raw_pitch,yaw,throttle,roll,pitch,buttons\n")
        log.info("Recording stick readings to %s", os.path.basename(path))

    def record(self, event, raw=None, out=None, buttons=0):
        if self.recorder is None:
            return
        t = time.perf_counter() - self.t0
        if raw is None:
            self.recorder.write(f"{t:.4f},{event},,,,,,,,,\n")
        else:
            self.recorder.write(f"{t:.4f},{event},{raw[0]:.4f},{raw[1]:.4f},{raw[2]:.4f},{raw[3]:.4f},"
                                f"{out[0]:.4f},{out[1]:.4f},{out[2]:.4f},{out[3]:.4f},{buttons}\n")

    # --- virtual controller -------------------------------------------------
    def open_pad(self, tries=3):
        import gc
        import vgamepad  # creates the connection to ViGEmBus on import
        from vgamepad.win import virtual_gamepad as vg
        from vgamepad.win import vigem_client as vcli
        for attempt in range(1, tries + 1):
            try:
                self.pad = vgamepad.VX360Gamepad()
                break
            except Exception as exc:  # noqa: BLE001
                if attempt == tries:
                    raise
                reason = str(exc)
            # Sometimes the driver doesn't confirm a new controller in time
            # (TARGET_NOT_PLUGGED_IN) and leaves it half-made on the bus. Out here
            # the failed controller has no references left, so let it remove itself
            # while the old driver connection is still open, then close that
            # connection (the driver drops anything it still owns) and open a new one.
            gc.collect()
            log.info("Virtual controller not ready (try %d of %d): %s. Reconnecting to the driver and trying again",
                     attempt, tries, reason)
            old = vg.VBUS._busp
            vcli.vigem_disconnect(old)
            vcli.vigem_free(old)
            time.sleep(1.0)
            vg.VBUS._busp = vcli.vigem_alloc()
            vg.check_err(vcli.vigem_connect(vg.VBUS._busp))
        self.send_safe()
        log.info("Virtual Xbox 360 controller created" + (f" (try {attempt})" if attempt > 1 else ""))

    def send(self, lx, ly, rx, ry, buttons=0):
        report = self.pad.report
        report.sThumbLX, report.sThumbLY = lx, ly
        report.sThumbRX, report.sThumbRY = rx, ry
        report.wButtons = buttons
        report.bLeftTrigger = 0
        report.bRightTrigger = 0
        self.pad.update()

    def send_safe(self):
        """Sticks centred, throttle at the bottom."""
        if self.pad is not None:
            self.send(0, -32768, 0, 0, 0)

    # --- stick processing ---------------------------------------------------
    def process(self, norm: dict, now: float):
        shapers, gestures, config = self.shapers, self.gestures, self.config
        yaw = shapers["left_h"](norm["left_h"], now)
        throttle = shapers["left_v"](norm["left_v"], now)
        roll = shapers["right_h"](norm["right_h"], now)
        pitch = shapers["right_v"](norm["right_v"], now)
        if self.profile == "centerzero":
            # Stick at rest = zero throttle, stick fully up = full throttle.
            # Everything below the middle is also zero.
            throttle = 2.0 * max(0.0, throttle) - 1.0
        threshold = config["dial_threshold"]
        buttons = 0
        left_dial, right_dial = norm.get("camera", 0.0), norm.get("scroll", 0.0)
        release = threshold * 0.6   # a little hysteresis so a dial resting near the line does not chatter
        for value, sign, key in ((left_dial, 1, "left_dial_up"), (left_dial, -1, "left_dial_down"),
                                 (right_dial, 1, "right_dial_up"), (right_dial, -1, "right_dial_down")):
            v = value * sign
            buttons |= gestures[key](v > threshold, v < release, now)
        self.last_values = {"yaw": yaw, "throttle": throttle, "roll": roll, "pitch": pitch,
                            "left_dial": left_dial, "right_dial": right_dial, "buttons": buttons,
                            "raw_yaw": norm["left_h"], "raw_throttle": norm["left_v"],
                            "raw_roll": norm["right_h"], "raw_pitch": norm["right_v"]}
        self.record("s", (norm["left_h"], norm["left_v"], norm["right_h"], norm["right_v"]),
                    (yaw, throttle, roll, pitch), buttons)
        scale = float(config.get("endpoint_scale", 1.0))
        self.send(to_axis(yaw, scale), to_axis(throttle, scale), to_axis(roll, scale), to_axis(pitch, scale), buttons)

    # --- main loop ----------------------------------------------------------
    def run(self):
        period = 1.0 / max(20, int(self.config["poll_hz"]))
        stale = self.config["stale_ms"] / 1000.0
        said_waiting = False
        while not self.stop.is_set():
            reader = RM330Reader()
            try:
                reader.open()
            except Exception as exc:  # noqa: BLE001
                if not said_waiting:
                    said_waiting = True
                    log.info("Remote not available yet: %s", str(exc).splitlines()[0])
                self.status("WAITING for the remote. Switch it on and plug the USB cable into its bottom port.")
                self.stop.wait(0.25)   # look again soon, so a brief USB drop costs well under a second
                continue
            said_waiting = False
            self.connected = True
            for shaper in list(self.shapers.values()) + list(self.gestures.values()):
                shaper.reset()
            log.info("Remote connected. Calibration from the remote: %s", reader.calibration)
            self.record("connected")
            try:
                self.poll(reader, period, stale)
            except Exception as exc:  # noqa: BLE001
                log.info("Remote link lost: %s", exc)
                self.record("link_lost")
            finally:
                self.connected = False
                self.is_stale = False
                self.send_safe()
                try:
                    reader.close()
                except Exception:  # noqa: BLE001
                    pass
            if not self.stop.is_set():
                self.stop.wait(0.25)   # try again quickly after a dropped link
        self.send_safe()

    def poll(self, reader, period, stale):
        usb = reader._usb
        request = reader._request
        from dji_rc_emulator import duml
        now = time.perf_counter()
        next_send = now
        last_packet = now
        is_stale = False
        window_start, window_count = now, 0
        last_status = 0.0
        while not self.stop.is_set():
            now = time.perf_counter()
            if now >= next_send:
                usb.write(request)
                next_send += period
                if next_send < now:
                    next_send = now + period
            raw = usb.read(512, timeout=2)
            now = time.perf_counter()
            if raw:
                counts = None
                for packet in duml.extract_all_packets_from_bytes(raw):
                    parsed = duml.parse_raw_sticks(packet)
                    if parsed:
                        counts = parsed
                if counts:
                    last_packet = now
                    window_count += 1
                    if is_stale:
                        is_stale = self.is_stale = False
                        for shaper in list(self.shapers.values()) + list(self.gestures.values()):
                            shaper.reset()
                        log.info("Stick data is flowing again")
                        self.record("flowing")
                    self.process(reader.normalise(counts), now)
            if not is_stale and now - last_packet > stale:
                is_stale = self.is_stale = True
                self.send_safe()
                log.info("No stick data for %d ms: controller set to the safe position", int(stale * 1000))
                self.record("stale")
            if now - last_packet > 3.0:
                raise OSError("the remote stopped answering")
            if now - window_start >= 1.0:
                self.rate = window_count / (now - window_start)
                window_start, window_count = now, 0
            if now - last_status > 0.2:
                last_status = now
                if is_stale:
                    self.status("STALLED: no data from the remote. Throttle held at the bottom.")
                else:
                    v = self.last_values
                    self.status(f"READY  {self.rate:5.0f} readings/s   throttle {v.get('throttle', 0):+.2f}  "
                                f"yaw {v.get('yaw', 0):+.2f}  pitch {v.get('pitch', 0):+.2f}  roll {v.get('roll', 0):+.2f}")

    def status(self, text: str):
        if self.quiet or sys.stdout is None:
            return
        sys.stdout.write("\r " + text.ljust(100)[:100])
        sys.stdout.flush()

    # --- Liftoff ------------------------------------------------------------
    def request_launch(self, why: str = "") -> bool:
        """Start Liftoff through Steam unless it is already open. Returns False if it was open."""
        if liftoff_running():
            self.liftoff_state = "running"
            return False
        log.info("Starting Liftoff through Steam%s", f" ({why})" if why else "")
        self.liftoff_state = "starting"
        self.launch_requested = time.time()
        os.startfile(f"steam://rungameid/{LIFTOFF_APPID}")
        return True

    def watch_liftoff(self, launch: bool):
        """Keeps liftoff_state current. With launch=True, starts Liftoff once the remote is
        sending data, and sets liftoff_gone when Liftoff closes after a normal session.
        A Liftoff that closes within STARTUP_GRACE_S of starting is treated as a failed start:
        the bridge stays open so the user can try again."""
        if launch:
            self.liftoff_state = "waiting_remote"
            while not self.stop.is_set():
                if liftoff_running():
                    log.info("Liftoff is already running; not starting it again")
                    break
                if self.connected and self.rate > 20:
                    self.request_launch()
                    break
                self.stop.wait(0.5)
        seen = False
        while not self.stop.is_set():
            proc = liftoff_process()
            started = proc[1] if proc else None
            self.liftoff_pid = proc[0] if proc else None
            if started is not None:
                if not seen:
                    seen = True
                    self.liftoff_seen = True
                    self.liftoff_start_time = started
                self.liftoff_state = "running"
            elif seen:
                self.stop.wait(2.0)            # make sure it really closed
                if liftoff_running():
                    continue
                seen = False
                ran = time.time() - self.liftoff_start_time
                if ran < STARTUP_GRACE_S:
                    log.info("Liftoff closed %.0f s after starting; treating it as a failed start and staying open", ran)
                    self.liftoff_state = "closed_early"
                elif launch:
                    log.info("Liftoff closed; closing the bridge")
                    self.liftoff_state = "closed"
                    self.liftoff_gone.set()
                    self.stop.set()
                    return
                else:
                    log.info("Liftoff closed")
                    self.liftoff_state = "closed"
            elif self.liftoff_state == "starting" and time.time() - self.launch_requested > 180:
                log.info("Liftoff did not appear within three minutes; the bridge keeps running")
                self.liftoff_state = "not_found"
            elif self.liftoff_state == "running":
                self.liftoff_state = "idle"
            self.stop.wait(2.0)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--launch-liftoff", action="store_true")
    parser.add_argument("--profile", choices=("full", "centerzero"))
    parser.add_argument("--record", action="store_true")
    args = parser.parse_args()

    setup_logging()

    try:
        ctypes.windll.kernel32.SetConsoleTitleW("DJI RC to Liftoff bridge")
    except Exception:  # noqa: BLE001
        pass
    print("\n DJI RC to Liftoff bridge\n")
    if not single_instance():
        print(" The bridge is already running in another window. This one will close.")
        time.sleep(4)
        return 0

    config = load_config()
    profile = args.profile or config.get("profile", "full")
    print(f" Throttle profile: {'full travel (bottom = zero, middle = half, top = full)' if profile == 'full' else 'centre-zero (middle or below = zero, top = full)'}")
    print(" Close this window, or press Ctrl+C, to stop.\n")
    log.info("Bridge started, profile=%s", profile)

    bridge = Bridge(config, profile)
    if args.record:
        bridge.start_recording()
        print(" Recording stick readings for review (data/flights).\n")
    try:
        bridge.open_pad()
    except Exception as exc:  # noqa: BLE001
        log.info("Virtual controller could not be created: %s", exc)
        print(f" The virtual Xbox controller could not be created: {exc}")
        print(" Close this window and start it again. Still failing? Check the ViGEm Bus Driver is installed.")
        input(" Press Enter to close.")
        return 1

    watcher = threading.Thread(target=bridge.watch_liftoff, args=(args.launch_liftoff,), daemon=True)
    watcher.start()
    try:
        bridge.run()
    except KeyboardInterrupt:
        pass
    finally:
        bridge.stop.set()
        bridge.send_safe()
        if bridge.recorder is not None:
            bridge.record("stopped")
            bridge.recorder.close()
        log.info("Bridge stopped")
    print("\n\n Bridge stopped.")
    time.sleep(1.5)
    return 0


if __name__ == "__main__":
    sys.exit(main())
