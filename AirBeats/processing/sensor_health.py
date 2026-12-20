# =============================================================================
# AirBeats — Disconnected (floating) sensor guard
# processing/sensor_health.py
#
# An analog pin with nothing connected "floats": it picks up hum, hand
# capacitance and the previous channel's voltage, and looks like movement.
# A floating flex channel must never play a note.
#
# Two checks, either one marks a channel as disconnected:
#   1. Firmware probe (reliable): the board briefly enables the pin's
#      internal pull-up; a floating pin jumps to ~1023, a wired divider
#      barely moves. It reports "FLOAT <mask>" (serial_reader -> packet
#      key "fw_floating").
#   2. Noise check (fallback for old firmware): a wired divider with its
#      0.1 uF capacitor has ~0.3-2 ADC counts of sample-to-sample noise; a
#      floating pin has far more. Robust estimate over the last 0.5 s:
#         d = x[n] - 2x[n-1] + x[n-2]
#         noise = 1.4826 * median(|d|) / sqrt(6)
#      The MEDIAN matters: a fast real bend or a firm press makes a few huge
#      d values at its edges. On a real recording, std(d) flagged the
#      pressure pad 27 % of the time during normal presses; the median never
#      did (max 5.4). Hysteresis: on above FLOATING_NOISE_ADC, off below half.
#
# A disconnected channel reads 0 % (flex) / 0 % (pressure), so it cannot
# start notes or gestures, and a note it was holding is released.
# =============================================================================

import collections
import math

import numpy as np

import config

NAMES = ["Pressure", "Flex1", "Flex2", "Flex3", "Flex4"]


class FloatingDetector:
    def __init__(self):
        n = max(8, int(0.5 * config.SAMPLE_RATE_HZ))
        self._buf = [collections.deque(maxlen=n) for _ in range(5)]
        self._noisy = [False] * 5
        self.noise = [0.0] * 5

    def update(self, adc: list, fw_mask=None) -> list:
        """adc = [pressure, flex1..4]; returns [floating?] for the 5 channels."""
        thr = config.FLOATING_NOISE_ADC
        for i, v in enumerate(adc):
            b = self._buf[i]
            b.append(v)
            if len(b) >= 8:
                x = np.fromiter(b, dtype=float)
                d = np.abs(np.diff(x, 2))
                self.noise[i] = float(1.4826 * np.median(d) / math.sqrt(6))
                if self._noisy[i]:
                    self._noisy[i] = self.noise[i] > thr / 2
                else:
                    self._noisy[i] = self.noise[i] > thr
        fw = fw_mask or [False] * 5
        return [bool(fw[i] or self._noisy[i]) for i in range(5)]

    def reset(self):
        for b in self._buf:
            b.clear()
        self._noisy = [False] * 5
