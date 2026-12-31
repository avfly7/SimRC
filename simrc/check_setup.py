"""Setup check: can SimRC read the remote and create the virtual Xbox controller?

Read-only for the remote (the same two read requests SimRC always sends).
Exit code 0 when both work.
"""
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "vendor"))

from rm330_reader import RM330Reader  # noqa: E402


def main() -> int:
    ok = True
    reader = RM330Reader()
    try:
        reader.open()
        readings = 0
        start = time.monotonic()
        while time.monotonic() - start < 1.0:
            if reader.read_counts() is not None:
                readings += 1
        if readings < 20:
            print(f"  X   The remote answered only {readings} times in a second. Try another cable or port.")
            ok = False
        else:
            print(f"  OK  Reading the remote: {readings} readings a second.")
        if reader.calibration is None:
            print("  !   The remote's stick calibration could not be read. SimRC will use typical values.")
    except Exception as exc:  # noqa: BLE001
        print(f"  X   SimRC could not open the remote: {exc}")
        print("      Check that the remote is on and that steps 3 and 4 finished, then replug it.")
        ok = False
    finally:
        try:
            reader.close()
        except Exception:  # noqa: BLE001
            pass

    try:
        import vgamepad
        pad = vgamepad.VX360Gamepad()
        del pad
        print("  OK  Virtual Xbox controller works.")
    except Exception as exc:  # noqa: BLE001
        print(f"  X   The virtual Xbox controller could not be created: {exc}")
        print("      Check that the ViGEm Bus Driver is installed (step 2). A restart can help.")
        ok = False
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
