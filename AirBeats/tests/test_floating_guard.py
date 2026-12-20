# Disconnected-sensor (floating) guard regression tests
# Run with: python tests/test_floating_guard.py
import math
import os
import struct
import sys

import numpy as np

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(_HERE, ".."))

import config
from acquisition.serial_reader import FRAME_START, SerialReader, crc8
from music.mapping import MusicalMapping
from processing.calibration import Calibration
from processing.filters import SignalProcessor
from processing.sensor_health import FloatingDetector

_FRAME_FMT = "<HI5H6h"


class FakeSerial:
    """In-memory fake pyserial object for hardware-free SerialReader tests."""

    def __init__(self, data: bytes = b""):
        self._data = bytearray(data)
        self.is_open = True

    def feed(self, data: bytes):
        self._data.extend(data)

    @property
    def in_waiting(self) -> int:
        return len(self._data)

    def read(self, size: int = 1) -> bytes:
        if not self._data:
            return b""
        n = min(size, len(self._data))
        out = bytes(self._data[:n])
        del self._data[:n]
        return out

    def readline(self) -> bytes:
        if not self._data:
            return b""
        idx = self._data.find(b"\n")
        if idx == -1:
            out = bytes(self._data)
            self._data.clear()
            return out
        out = bytes(self._data[:idx + 1])
        del self._data[:idx + 1]
        return out


def make_reader(data: bytes = b"", protocol: str = "csv") -> SerialReader:
    reader = SerialReader(port="FAKE", baud=115200, protocol=protocol)
    reader._serial = FakeSerial(data)
    reader._connected = True
    return reader


def make_csv_v2(seq, t_us, pressure, flex, accel, gyro) -> bytes:
    fields = [
        str(seq),
        str(t_us),
        str(pressure),
        *[str(f) for f in flex],
        *[str(a) for a in accel],
        *[str(g) for g in gyro],
    ]
    body = ",".join(fields)
    c = crc8(body.encode("ascii"))
    return f"{body},{c}\r\n".encode("ascii")


def make_binary_frame(seq, t_us, pressure, flex, accel_mg, gyro_ddeg) -> bytes:
    payload = struct.pack(
        _FRAME_FMT,
        seq,
        t_us,
        pressure,
        flex[0],
        flex[1],
        flex[2],
        flex[3],
        accel_mg[0],
        accel_mg[1],
        accel_mg[2],
        gyro_ddeg[0],
        gyro_ddeg[1],
        gyro_ddeg[2],
    )
    return bytes([FRAME_START]) + payload + bytes([crc8(payload)])


def make_calibrated_system():
    """Calibration + SignalProcessor with known straight/bent endpoints."""
    cal = Calibration()
    for i in range(4):
        cal.set_flex_straight(i, 300)
        cal.set_flex_bent(i, 400)
    cal.set_pressure_max(1000)
    proc = SignalProcessor(cal)
    return cal, proc


def make_raw_packet(pressure=500, flex=None, fw_floating=None, seq=0):
    return {
        "seq": seq,
        "timestamp_us": seq * 20000,
        "timestamp_ms": seq * 20,
        "pressure": pressure,
        "flex": list(flex) if flex is not None else [300, 300, 300, 300],
        "accelerometer": [0.0, 0.0, 1.0],
        "gyroscope": [0.0, 0.0, 0.0],
        "fw_floating": fw_floating,
    }


print("=" * 60)
print("Floating-Sensor Guard Regression Tests")
print("=" * 60)

# =============================================================================
# 1. FloatingDetector (processing/sensor_health.py)
# =============================================================================
print()
half_sec_n = max(8, int(0.5 * config.SAMPLE_RATE_HZ))

# 1a: Steady values with ~1 count noise are never flagged
det = FloatingDetector()
rng = np.random.default_rng(42)
for k in range(half_sec_n * 4):
    adc = [int(round(300 + rng.normal(0.0, 1.0))) for _ in range(5)]
    flagged = det.update(adc)
    assert not any(flagged), (
        f"Steady signal (~1 count noise) flagged at sample {k}: {flagged}, noise={det.noise}"
    )
print("  PASS: Steady values with ~1 count noise are never flagged")

# 1b: Uniform random 200-900 values flagged within 0.5 s of samples
det = FloatingDetector()
rng = np.random.default_rng(123)
target_ch = 2
n_05s = int(config.SAMPLE_RATE_HZ * 0.5)
flagged_at = None
for k in range(1, n_05s + 1):
    adc = [300, 300, 300, 300, 300]
    adc[target_ch] = int(rng.uniform(200, 900))
    res = det.update(adc)
    if res[target_ch] and flagged_at is None:
        flagged_at = k
    assert not any(res[i] for i in range(5) if i != target_ch), (
        f"Clean channels must not be flagged at sample {k}: {res}"
    )
assert flagged_at is not None and flagged_at <= n_05s, (
    f"Random 200-900 channel should be flagged within {n_05s} samples (0.5 s); "
    f"got flagged_at={flagged_at}, noise={det.noise[target_ch]:.2f}"
)
assert det.noise[target_ch] > config.FLOATING_NOISE_ADC
print(f"  PASS: Uniform random 200-900 flagged at sample {flagged_at}/{n_05s} (<= 0.5 s)")

# 1c: Fast clean step (585 -> 285 over 5 samples, then flat) is NOT flagged at any point
det = FloatingDetector()
ramp = np.linspace(585.0, 285.0, 5).tolist()
step_seq = [585.0] * half_sec_n + ramp + [285.0] * half_sec_n
max_noise_step = 0.0
for k, val in enumerate(step_seq):
    adc = [300.0, val, 300.0, 300.0, 300.0]
    res = det.update(adc)
    assert not any(res), (
        f"Clean 5-sample step (585 -> 285) flagged at sample {k}: {res}, noise={det.noise}"
    )
    if det.noise[1] > max_noise_step:
        max_noise_step = det.noise[1]
assert max_noise_step < 2.0, (
    f"Median estimator should ignore clean step edges (expected noise < 2.0, got {max_noise_step:.2f})"
)
print(f"  PASS: Fast clean step (585 -> 285 over 5 samples) never flagged (max noise={max_noise_step:.2f})")

# Also verify an abrupt 1-sample step (585 -> 285) is ignored by the median estimator
det = FloatingDetector()
sharp_seq = [585.0] * half_sec_n + [285.0] * half_sec_n
for k, val in enumerate(sharp_seq):
    res = det.update([300.0, val, 300.0, 300.0, 300.0])
    assert not any(res), (
        f"Clean 1-sample step (585 -> 285) flagged at sample {k}: {res}, noise={det.noise}"
    )
print("  PASS: Abrupt 1-sample step (585 -> 285) never flagged")

# 1d: Hysteresis — once flagged, noise between thr/2 and thr keeps it flagged
det = FloatingDetector()
thr = config.FLOATING_NOISE_ADC
rng = np.random.default_rng(7)
ch = 1
# First drive channel above threshold with uniform 200-900 noise
for _ in range(half_sec_n):
    adc = [300.0] * 5
    adc[ch] = float(rng.uniform(200, 900))
    res = det.update(adc)
assert res[ch] is True, f"Channel should be flagged before hysteresis check (noise={det.noise[ch]:.2f})"

# Alternating wave: |diff(x, 2)| = 4*A identically -> noise = 1.4826 * 4 * A / sqrt(6)
# Choose A so noise sits at 0.75 * thr (strictly inside (thr/2, thr)).
target_noise = 0.75 * thr
amp = target_noise * math.sqrt(6) / (1.4826 * 4.0)
for k in range(half_sec_n + 5):
    adc = [300.0] * 5
    adc[ch] = 300.0 + (amp if k % 2 == 0 else -amp)
    res = det.update(adc)
    assert res[ch] is True, (
        f"Hysteresis failed at sample {k}: noise={det.noise[ch]:.2f} in ({thr/2:.1f}, {thr:.1f}) "
        f"should remain flagged"
    )
assert thr / 2 < det.noise[ch] < thr, (
    f"Expected mid-band noise in ({thr/2:.1f}, {thr:.1f}), got {det.noise[ch]:.2f}"
)

# Dropping well below thr/2 clears the flag
for _ in range(half_sec_n):
    res = det.update([300.0] * 5)
assert res[ch] is False, (
    f"Flag should clear once noise drops below {thr/2:.1f} (got noise={det.noise[ch]:.2f})"
)
print(
    f"  PASS: Hysteresis holds flag in ({thr/2:.1f}, {thr:.1f}) "
    f"and clears below {thr/2:.1f}"
)

# 1e: fw_mask [F,F,F,T,F] flags channel 3 even with clean values
det = FloatingDetector()
fw_mask = [False, False, False, True, False]
for k in range(half_sec_n + 5):
    res = det.update([300, 300, 300, 300, 300], fw_mask=fw_mask)
    assert res == [False, False, False, True, False], (
        f"Expected fw_mask [F,F,F,T,F] to flag only channel 3 at sample {k}, got {res}"
    )
res_cleared = det.update([300, 300, 300, 300, 300], fw_mask=[False] * 5)
assert res_cleared == [False] * 5, (
    f"Expected clean channel 3 to clear when fw_mask clears, got {res_cleared}"
)
print("  PASS: fw_mask [F,F,F,T,F] flags channel 3 even with clean values")

# =============================================================================
# 2. SerialReader FLOAT line parsing (acquisition/serial_reader.py)
# =============================================================================
print()
# 2a: CSV mode "FLOAT 24" -> [F, F, F, T, T]
csv_pkt_bytes = make_csv_v2(
    seq=1,
    t_us=20000,
    pressure=500,
    flex=[300, 310, 320, 330],
    accel=[0.0, 0.0, 1.0],
    gyro=[0.0, 0.0, 0.0],
)
reader = make_reader(b"FLOAT 24\r\n" + csv_pkt_bytes, protocol="csv")
pkt_msg = reader.read_packet()
assert pkt_msg is None, f"FLOAT line must not be returned as a packet, got {pkt_msg}"
assert reader.fw_floating == [False, False, False, True, True], (
    f"Expected [F,F,F,T,T] for FLOAT 24, got {reader.fw_floating}"
)
assert reader.stats.corrupted_total == 0, (
    f"FLOAT line must not be counted corrupted, got {reader.stats.corrupted_total}"
)
pkt = reader.read_packet()
assert pkt is not None and pkt["seq"] == 1, f"Expected CSV v2 packet seq=1, got {pkt}"
assert pkt["fw_floating"] == [False, False, False, True, True], (
    f"Expected next CSV v2 packet to carry fw_floating=[F,F,F,T,T], got {pkt.get('fw_floating')}"
)
assert reader.stats.corrupted_total == 0
print("  PASS: CSV 'FLOAT 24' sets fw_floating=[F,F,F,T,T], skipped cleanly, attached to next packet")

# 2b: Binary mode b"FLOAT 1\r\n" between frames -> [T, F, F, F, F]
f1 = make_binary_frame(
    seq=10,
    t_us=100000,
    pressure=500,
    flex=[300, 310, 320, 330],
    accel_mg=[0, 0, 1000],
    gyro_ddeg=[0, 0, 0],
)
f2 = make_binary_frame(
    seq=11,
    t_us=120000,
    pressure=505,
    flex=[302, 312, 322, 332],
    accel_mg=[0, 0, 1000],
    gyro_ddeg=[0, 0, 0],
)
reader = make_reader(f1 + b"FLOAT 1\r\n" + f2, protocol="binary")
p1 = reader.read_packet()
assert p1 is not None and p1["seq"] == 10
assert p1["fw_floating"] is None, f"First frame before FLOAT should have fw_floating=None, got {p1['fw_floating']}"
p2 = reader.read_packet()
assert p2 is not None and p2["seq"] == 11
assert reader.fw_floating == [True, False, False, False, False], (
    f"Expected [T,F,F,F,F] for FLOAT 1, got {reader.fw_floating}"
)
assert p2["fw_floating"] == [True, False, False, False, False], (
    f"Expected next binary frame to carry fw_floating=[T,F,F,F,F], got {p2.get('fw_floating')}"
)
assert reader.stats.corrupted_total == 0, (
    f"FLOAT line between binary frames must not count corrupted, got {reader.stats.corrupted_total}"
)
print("  PASS: Binary 'FLOAT 1' between frames sets fw_floating=[T,F,F,F,F] and attaches to next frame")

# =============================================================================
# 3. SignalProcessor.process (processing/filters.py)
# =============================================================================
print()
# 3a: Baseline check — calibrated reading reads clearly bent (flex_pct > 0)
_, proc = make_calibrated_system()
base_pkt = proc.process(make_raw_packet(pressure=500, flex=[380, 380, 380, 380], fw_floating=None))
assert all(v > 0.5 for v in base_pkt["flex_pct"]), (
    f"Expected all flex_pct > 0.5 before floating flag, got {base_pkt['flex_pct']}"
)
assert base_pkt["pressure_pct"] > 0.4, (
    f"Expected pressure_pct > 0.4 before floating flag, got {base_pkt['pressure_pct']}"
)
assert base_pkt["sensor_floating"] == [False] * 5

# 3b: Flex2 (5-channel index 2) floating -> flex_pct[1] == 0.0, sensor_floating[2] is True
_, proc = make_calibrated_system()
float_flex2 = proc.process(
    make_raw_packet(
        pressure=500,
        flex=[380, 380, 380, 380],
        fw_floating=[False, False, True, False, False],
    )
)
assert float_flex2["sensor_floating"][2] is True, (
    f"Expected sensor_floating[2] True, got {float_flex2['sensor_floating']}"
)
assert float_flex2["flex_pct"][1] == 0.0, (
    f"Expected flex_pct[1] == 0.0 when Flex2 floating, got {float_flex2['flex_pct']}"
)
assert float_flex2["flex_pct"][0] > 0.5 and float_flex2["flex_pct"][2] > 0.5 and float_flex2["flex_pct"][3] > 0.5, (
    f"Non-floating flex channels should stay > 0.5, got {float_flex2['flex_pct']}"
)
assert float_flex2["pressure_pct"] > 0.4
print("  PASS: Flex2 floating zeros flex_pct[1] and sets sensor_floating[2]=True")

# 3c: config.FLOATING_GUARD = False -> value is NOT zeroed (restore flag afterwards)
orig_guard = config.FLOATING_GUARD
try:
    config.FLOATING_GUARD = False
    _, proc = make_calibrated_system()
    unguarded = proc.process(
        make_raw_packet(
            pressure=500,
            flex=[380, 380, 380, 380],
            fw_floating=[False, False, True, False, False],
        )
    )
finally:
    config.FLOATING_GUARD = orig_guard

assert config.FLOATING_GUARD == orig_guard
assert unguarded["sensor_floating"][2] is True, (
    f"sensor_floating[2] should still report True when guard is off: {unguarded['sensor_floating']}"
)
assert unguarded["flex_pct"][1] > 0.5, (
    f"With FLOATING_GUARD=False, flex_pct[1] must NOT be zeroed; got {unguarded['flex_pct'][1]}"
)
print("  PASS: FLOATING_GUARD=False leaves flex_pct[1] unzeroed (and flag restored)")

# 3d: Pressure floating (index 0) -> pressure_pct == 0.0
_, proc = make_calibrated_system()
float_press = proc.process(
    make_raw_packet(
        pressure=500,
        flex=[380, 380, 380, 380],
        fw_floating=[True, False, False, False, False],
    )
)
assert float_press["sensor_floating"][0] is True
assert float_press["pressure_pct"] == 0.0, (
    f"Expected pressure_pct == 0.0 when pressure floating, got {float_press['pressure_pct']}"
)
assert all(v > 0.5 for v in float_press["flex_pct"]), (
    f"Flex channels should remain > 0.5 when only pressure floats, got {float_press['flex_pct']}"
)
print("  PASS: Pressure floating zeros pressure_pct and leaves flex_pct intact")

# =============================================================================
# 4. End-to-end with MusicalMapping (music/mapping.py)
# =============================================================================
print()
# 4a: A finger that is bent and floating never starts a note
_, proc = make_calibrated_system()
mapping = MusicalMapping()
mapping._guard_packets = 0
for seq in range(config.NOTE_DEBOUNCE_PACKETS + 5):
    processed = proc.process(
        make_raw_packet(
            pressure=600,
            flex=[300, 390, 300, 300],
            fw_floating=[False, False, True, False, False],
            seq=seq,
        )
    )
    state = mapping.update(processed)
    assert state["active_notes"] == [], (
        f"Bent floating finger started note at packet {seq}: {state['active_notes']}"
    )
    assert state["held_notes"] == [], (
        f"Bent floating finger held note at packet {seq}: {state['held_notes']}"
    )
print("  PASS: Bent and floating finger never starts a note")

# 4b: A finger holding a note that becomes floating is released within NOTE_DEBOUNCE_PACKETS + 1
_, proc = make_calibrated_system()
mapping = MusicalMapping()
mapping._guard_packets = 0
started = None
for seq in range(config.NOTE_DEBOUNCE_PACKETS + 2):
    processed = proc.process(
        make_raw_packet(
            pressure=600,
            flex=[300, 390, 300, 300],
            fw_floating=[False, False, False, False, False],
            seq=seq,
        )
    )
    state = mapping.update(processed)
    if state["active_notes"]:
        started = state["active_notes"][0]
        break
assert started is not None and started["finger"] == 1, (
    f"Expected finger 1 to start a note before becoming floating, got {started}"
)
expected_midi = started["midi_note"]
assert expected_midi in state["held_notes"]

# Now mark Flex2 (index 2, finger 1) floating while raw ADC stays bent (390)
released_after = None
max_packets = config.NOTE_DEBOUNCE_PACKETS + 1
for step in range(1, max_packets + 1):
    processed = proc.process(
        make_raw_packet(
            pressure=600,
            flex=[300, 390, 300, 300],
            fw_floating=[False, False, True, False, False],
            seq=100 + step,
        )
    )
    state = mapping.update(processed)
    if any(n["finger"] == 1 and n["midi_note"] == expected_midi for n in state["released_notes"]):
        released_after = step
        break

assert released_after is not None and released_after <= max_packets, (
    f"Held note on finger 1 should be released within {max_packets} packets after floating; "
    f"got released_after={released_after}, held_notes={state['held_notes']}"
)
assert expected_midi not in state["held_notes"], (
    f"Note {expected_midi} should no longer be held after release: {state['held_notes']}"
)
print(
    f"  PASS: Held note on finger 1 released {released_after} packets after becoming floating "
    f"(<= {max_packets})"
)

print()
print("=" * 60)
print("All floating-guard tests passed.")
print("=" * 60)
