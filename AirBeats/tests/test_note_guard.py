# Tests for the startup note guard, note debounce, piano envelope and
# muting during calibration. No hardware required.
# Run with: python tests/test_note_guard.py
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(_HERE, ".."))

import numpy as np

import config
from music.mapping import MusicalMapping
from music.synthesizer import INSTRUMENT_PRESETS, Voice

print("=" * 60)
print("Note guard / debounce / envelope tests")
print("=" * 60)

config.NOTE_DEBOUNCE_PACKETS = 2
config.STARTUP_NOTE_GUARD_S  = 1.0
GUARD = int(config.STARTUP_NOTE_GUARD_S * config.SAMPLE_RATE_HZ)


def _packet(flex):
    return {"flex_pct": list(flex), "pressure_pct": 0.5, "roll": 0.0,
            "pitch": 0.0, "motion_intensity": 0.0,
            "gesture_id": -1, "gesture_name": "UNKNOWN"}


def _on(res):
    return [n["midi_note"] for n in res["active_notes"]]


def _off(res):
    return [n["midi_note"] for n in res["released_notes"]]


# --- 1. Startup guard: a bent finger plays nothing during the first second
m = MusicalMapping()
for k in range(GUARD):
    assert _on(m.update(_packet([0.9, 0, 0, 0]))) == [], f"note during guard at {k}"
# After the guard it needs the debounce packets, then plays
assert _on(m.update(_packet([0.9, 0, 0, 0]))) == []
assert _on(m.update(_packet([0.9, 0, 0, 0]))) == [76]
print("PASS: no note during the startup guard; a bent finger plays after it")

# --- 2. Debounce: one noisy packet above the threshold starts nothing
m = MusicalMapping()
for _ in range(GUARD):
    m.update(_packet([0, 0, 0, 0]))
for _ in range(10):                      # alternating spike / rest
    assert _on(m.update(_packet([0, 0.5, 0, 0]))) == []
    assert _on(m.update(_packet([0, 0.0, 0, 0]))) == []
print("PASS: single-packet spikes never start a note")

# --- 3. Debounce on release: one dip below OFF does not stop a held note
m = MusicalMapping()
for _ in range(GUARD):
    m.update(_packet([0, 0, 0, 0]))
m.update(_packet([0.8, 0, 0, 0]))
assert _on(m.update(_packet([0.8, 0, 0, 0]))) == [76]
assert _off(m.update(_packet([0.1, 0, 0, 0]))) == []      # one dip
assert _off(m.update(_packet([0.8, 0, 0, 0]))) == []      # back up: still held
assert _off(m.update(_packet([0.1, 0, 0, 0]))) == []
assert _off(m.update(_packet([0.1, 0, 0, 0]))) == [76]    # two in a row: stops
print("PASS: held note survives one noisy dip and stops on a real release")

# --- 4. Piano envelope: strike, fade to a held level, smooth release
fs, blk = 44100, 256
v = Voice(76, 127, INSTRUMENT_PRESETS["piano"], fs)
levels = [np.abs(v.render(blk)).max() for _ in range(int(3.0 * fs / blk))]
strike, held = max(levels[:5]), levels[-1]
assert strike > 0.7, f"strike too quiet: {strike}"
assert 0.15 < held < 0.4 * strike, f"held level should settle well below the strike: {held}"
assert abs(levels[-1] - levels[-40]) < 0.01, "level must hold steady while bent"
v.note_off()
rel = []
while not v.is_done:
    rel.append(v.render(blk))
    assert len(rel) < 100, "release never finished"
rel = np.concatenate(rel)
assert len(rel) / fs < 0.35, f"release too long: {len(rel)/fs:.2f}s"
# No jump at the end of the release: the last samples are already ~silent
assert np.abs(rel[-blk:]).max() < 0.01, "release ends with an audible jump"
print(f"PASS: piano strike {strike:.2f} -> held {held:.2f}, "
      f"smooth release in {len(rel)/fs*1000:.0f} ms")

# --- 5. Envelope is continuous across blocks (no clicks between blocks)
v = Voice(69, 100, INSTRUMENT_PRESETS["piano"], fs)
v2 = Voice(69, 100, INSTRUMENT_PRESETS["piano"], fs)
one = v.render(blk * 8)
many = np.concatenate([v2.render(blk) for _ in range(8)])
assert np.allclose(one, many, atol=1e-5), "block size changes the output"
print("PASS: output is identical whatever the block size")

print()
print("All note guard tests passed.")
