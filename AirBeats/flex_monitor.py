# =============================================================================
# AirBeats — Live flex monitor
# flex_monitor.py
#
# Shows the real numbers from the glove, updated 10 times a second:
#   raw    : ADC reading from the board right now
#   min-max: lowest and highest reading since the monitor started
#            (bend each finger fully once to see its real range)
#   bend   : the bend % the app would use, from calibration.json
#            (same code as the app: dead band and glitch check included)
#   state  : BENT (would play), LOOSE (contact dropout), or blank
#
# Run:  python flex_monitor.py        (close the app / Serial Monitor first:
#                                      only one program can use the port)
# Quit: Ctrl+C
# =============================================================================

import os
import sys
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import config
from acquisition.serial_reader import SerialReader
from processing.calibration import Calibration


def main():
    cal = Calibration()
    cal.load(config.CALIBRATION_FILE)

    reader = SerialReader()
    if not reader.connect():
        print("Could not open the port. Close the AirBeats app and the "
              "Arduino Serial Monitor, then try again.")
        return

    adc_max = (1 << config.ADC_RESOLUTION_BITS) - 1
    lo = [None] * 4
    hi = [None] * 4
    p_lo = p_hi = None
    last_print = 0.0

    print()
    print("Calibration in use (straight -> bent):  " + "   ".join(
        f"F{i+1} {f.straight_adc:.0f}->{f.bent_adc:.0f}" for i, f in enumerate(cal.flex)))
    print("Bend each finger fully once to see its real range. Ctrl+C to quit.")
    print()
    header = "  ".join(f"F{i+1} raw  min-max  range  bend  state   " for i in range(4))
    print(header + "Press raw  min-max")

    try:
        while True:
            pkt = reader.read_packet()
            if pkt is None:
                if not reader.is_connected:
                    print("\nGlove disconnected.")
                    return
                continue

            flex = pkt["flex"]
            for i, v in enumerate(flex):
                lo[i] = v if lo[i] is None else min(lo[i], v)
                hi[i] = v if hi[i] is None else max(hi[i], v)
            p = pkt["pressure"]
            p_lo = p if p_lo is None else min(p_lo, p)
            p_hi = p if p_hi is None else max(p_hi, p)

            now = time.time()
            if now - last_print < 0.1:      # 10 updates per second
                continue
            last_print = now

            cols = []
            for i, v in enumerate(flex):
                f = cal.flex[i]
                pct = f.to_percent(v)
                rail = v <= config.FLEX_RAIL_MARGIN_ADC or v >= adc_max - config.FLEX_RAIL_MARGIN_ADC
                moved = (v - f.straight_adc) * (1 if f.range_adc > 0 else -1)
                glitch = moved > abs(f.range_adc) + max(abs(f.range_adc),
                                                       config.FLEX_GLITCH_MARGIN_ADC)
                if rail or glitch:
                    state = "LOOSE"
                elif pct >= config.NOTE_ON_THRESHOLD:
                    state = "BENT"
                else:
                    state = ""
                cols.append(f"   {v:4d}  {lo[i]:3d}-{hi[i]:<4d} {hi[i]-lo[i]:4d}  "
                            f"{pct*100:3.0f}%  {state:<6}")
            line = " ".join(cols) + f"  {p:4d}  {p_lo:3d}-{p_hi:<4d}"
            sys.stdout.write("\r" + line)
            sys.stdout.flush()
    except KeyboardInterrupt:
        print("\n")
        print("Range seen per finger (max - min): " + "  ".join(
            f"F{i+1}={hi[i]-lo[i]}" for i in range(4) if lo[i] is not None))
    finally:
        reader.disconnect()


if __name__ == "__main__":
    main()
