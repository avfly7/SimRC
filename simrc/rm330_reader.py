"""Read-only stick reader for the stock DJI RC (RM330) over USB.

Only two requests are ever sent to the remote, both of them reads:
  0x38  stick calibration (min, centre, max per channel)
  0xF5  raw stick and dial positions

Nothing is written to the remote's settings: no simulator-mode switch, no
calibration write, no ADB.

The protocol code (packet format, channel order, left-stick polarity) comes
from DJI-RC-Emulator by deviver, MIT licence, see vendor/README.md.
"""
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

from dji_rc_emulator import duml  # noqa: E402
from dji_rc_emulator.usb_transport import USBBulkTransport  # noqa: E402

RM330_PID = 0x1023
CHANNELS = duml.RAW_CHANNEL_ORDER  # right_h, right_v, left_v, left_h, camera, scroll
NAMES = {
    "right_h": "right stick left/right",
    "right_v": "right stick up/down",
    "left_v": "left stick up/down",
    "left_h": "left stick left/right",
    "camera": "left dial",
    "scroll": "right dial",
}


class RM330Reader:
    """Polls the remote and returns each channel as a float from -1.0 to +1.0."""

    def __init__(self):
        self._usb = USBBulkTransport()
        self.calibration = None
        self._request = duml.build_read_raw_sticks()

    def open(self):
        self._usb.open(pid=RM330_PID)
        self.calibration = self._read_calibration()

    def close(self):
        self._usb.close()

    def _read_calibration(self):
        deadline = time.monotonic() + 1.0
        while time.monotonic() < deadline:
            self._usb.write(duml.build_read_calibration())
            raw = self._usb.read(512, timeout=50)
            if not raw:
                continue
            for packet in duml.extract_all_packets_from_bytes(raw):
                calibration = duml.parse_calibration(packet)
                if calibration:
                    return calibration
        return None

    def read_counts(self, timeout_ms: int = 20):
        """One request, one answer. Returns the raw counts, or None on timeout."""
        self._usb.write(self._request)
        deadline = time.monotonic() + timeout_ms / 1000.0
        while True:
            raw = self._usb.read(512, timeout=timeout_ms)
            if raw:
                for packet in duml.extract_all_packets_from_bytes(raw):
                    counts = duml.parse_raw_sticks(packet)
                    if counts:
                        return counts
            if time.monotonic() >= deadline:
                return None

    def normalise(self, counts) -> dict:
        """Raw counts to -1..+1 per channel, using the remote's own calibration."""
        out = {}
        for index, name in enumerate(CHANNELS):
            if index >= len(counts):
                break
            value = counts[index]
            triple = None
            if self.calibration and index < len(self.calibration):
                triple = self.calibration[index]
            if triple:
                low, centre, high = triple
                if value >= centre:
                    norm = (value - centre) / max(1, high - centre)
                else:
                    norm = (value - centre) / max(1, centre - low)
            else:
                norm = (value - 2048) / 1638.0
            norm = max(-1.0, min(1.0, norm))
            if name in duml.RAW_INVERTED_CHANNELS:
                norm = -norm
            out[name] = norm
        return out
