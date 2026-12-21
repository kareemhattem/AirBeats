# KNN, units, and replay regression tests — run with: python tests/test_knn_units_replay.py
import csv
import math
import os
import struct
import sys
import tempfile

import numpy as np

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(_HERE, ".."))

import config
from gesture_recognition.note_knn import NoteKNN
from music.mapping import MusicalMapping
from processing.units import adc_to_volts, divider_resistance
from storage.replay import ReplaySource, export_midi


def build_synthetic_dataset():
    """
    Synthetic poses where bending finger 3 (index 2) drags finger 4 (index 3)
    to ~0.45, while finger 4 should NOT trigger in that pose.
    """
    rng = np.random.default_rng(123)
    poses = [
        ([0.00, 0.00, 0.00, 0.00], [0, 0, 0, 0]),  # relaxed
        ([0.00, 0.00, 0.85, 0.45], [0, 0, 1, 0]),  # finger 3 drags finger 4
        ([0.00, 0.00, 0.00, 0.45], [0, 0, 0, 1]),  # finger 4 pressed alone
        ([0.00, 0.00, 0.85, 0.85], [0, 0, 1, 1]),  # fingers 3 and 4 together
    ]
    n_per_pose = 25
    xs, ys, pose_ids = [], [], []
    for pid, (center, label) in enumerate(poses):
        noise = rng.normal(0.0, 0.02, size=(n_per_pose, 4))
        xs.append(np.clip(np.array(center) + noise, 0.0, 1.0))
        ys.append(np.tile(label, (n_per_pose, 1)))
        pose_ids.append(np.full(n_per_pose, pid, dtype=int))
    return np.vstack(xs), np.vstack(ys), np.concatenate(pose_ids)


def parse_midi_note_ons(data: bytes) -> list:
    """Parse type-0 MIDI bytes and return [(status, note, vel), ...] for 0x90 events."""
    assert data[:4] == b"MThd", f"Expected MThd header, got {data[:4]!r}"
    hdr_len, fmt, ntracks, division = struct.unpack(">IHHH", data[4:14])
    assert hdr_len == 6 and fmt == 0 and ntracks == 1 and division == 480
    pos = 14
    assert data[pos:pos + 4] == b"MTrk", f"Expected MTrk chunk, got {data[pos:pos + 4]!r}"
    trk_len = struct.unpack(">I", data[pos + 4:pos + 8])[0]
    trk = data[pos + 8:pos + 8 + trk_len]

    i = 0
    note_ons = []
    while i < len(trk):
        # Skip variable-length delta time
        while trk[i] & 0x80:
            i += 1
        i += 1
        status = trk[i]
        i += 1
        if status == 0xFF:
            meta_type = trk[i]
            meta_len = trk[i + 1]
            i += 2 + meta_len
            if meta_type == 0x2F:
                break
        elif (status & 0xF0) in (0x80, 0x90):
            note, vel = trk[i], trk[i + 1]
            i += 2
            if status == 0x90:
                note_ons.append((status, note, vel))
        else:
            raise AssertionError(f"Unexpected MIDI status byte: {status:#x}")
    return note_ons


print("=" * 60)
print("KNN, Units, and Replay Regression Tests")
print("=" * 60)

# =============================================================================
# Test 1: NoteKNN crosstalk prediction, save/load, cross_validate
# =============================================================================
print()
X, Y, pose_ids = build_synthetic_dataset()
model = NoteKNN(k=7)
model.fit(X, Y, pose_ids)
assert model.trained is True

probe = [0.0, 0.0, 0.85, 0.45]
probs = model.predict_proba(probe)
assert probs[2] >= 0.6, f"Expected finger 3 (idx 2) prob >= 0.6, got {probs[2]}"
assert probs[3] < 0.6, f"Expected finger 4 (idx 3) prob < 0.6, got {probs[3]}"
print(f"  predict_proba({probe}) = {[round(float(p), 3) for p in probs]}")
print("  PASS: NoteKNN allows finger 3 and rejects dragged finger 4")

with tempfile.TemporaryDirectory() as tmpdir:
    model_path = os.path.join(tmpdir, "knn_test.npz")
    model.save(model_path)
    loaded = NoteKNN(k=7)
    assert loaded.load(model_path) is True
    assert loaded.trained is True
    assert np.allclose(loaded.X, model.X)
    assert np.allclose(loaded.Y, model.Y)
    assert np.array_equal(loaded.pose, model.pose)
    loaded_probs = loaded.predict_proba(probe)
    assert np.allclose(loaded_probs, probs), (
        f"Loaded model predictions differ: {loaded_probs} vs {probs}"
    )
print("  PASS: NoteKNN save/load round-trip preserves data and predictions")

cv = model.cross_validate(folds=5)
assert 0.0 <= cv["accuracy"] <= 1.0, f"Accuracy out of [0,1]: {cv['accuracy']}"
assert len(cv["per_finger"]) == 4
assert all(0.0 <= a <= 1.0 for a in cv["per_finger"])
print(f"  cross_validate accuracy = {cv['accuracy']:.3f}")
print("  PASS: NoteKNN cross_validate returns accuracy in [0, 1]")

# =============================================================================
# Test 2: MusicalMapping integration with NoteKNN gate and KNN_ENABLED flag
# =============================================================================
print()
pkt_crosstalk = {"flex_pct": [0.0, 0.0, 0.85, 0.45], "pressure_pct": 0.5}

def run_five_packets(mapping):
    started = set()
    for _ in range(5):
        res = mapping.update(pkt_crosstalk)
        for n in res["active_notes"]:
            started.add(n["finger"])
    return started

m_gated = MusicalMapping()
m_gated.note_gate = model
m_gated._guard_packets = 0
started_gated = run_five_packets(m_gated)
assert started_gated == {2}, (
    f"With KNN gate, expected only finger 2 to start, got {started_gated}"
)
print("  PASS: With KNN gate, only finger 2 starts on [0, 0, 0.85, 0.45]")

m_ungated = MusicalMapping()
m_ungated.note_gate = None
m_ungated._guard_packets = 0
started_ungated = run_five_packets(m_ungated)
assert started_ungated == {2, 3}, (
    f"Without KNN gate, expected fingers {{2, 3}} to start, got {started_ungated}"
)
print("  PASS: Without KNN gate, both fingers 2 and 3 start")

prev_knn_enabled = config.KNN_ENABLED
try:
    config.KNN_ENABLED = False
    m_disabled = MusicalMapping()
    m_disabled.note_gate = model
    m_disabled._guard_packets = 0
    started_disabled = run_five_packets(m_disabled)
    assert started_disabled == {2, 3}, (
        f"With KNN_ENABLED=False, gate should be ignored (expected {{2, 3}}, got {started_disabled})"
    )
finally:
    config.KNN_ENABLED = prev_knn_enabled
assert config.KNN_ENABLED == prev_knn_enabled
print("  PASS: With config.KNN_ENABLED=False, gate is ignored and flag restored")

# =============================================================================
# Test 3: processing/units.py
# =============================================================================
print()
assert math.isclose(adc_to_volts(1023), config.ADC_VREF_V, rel_tol=1e-12), (
    f"adc_to_volts(1023) should equal ADC_VREF_V ({config.ADC_VREF_V}), got {adc_to_volts(1023)}"
)
r_fixed = 34_000.0
r_mid = divider_resistance(config.ADC_VREF_V / 2.0, r_fixed)
assert math.isclose(r_mid, r_fixed, rel_tol=1e-12), (
    f"divider_resistance at VCC/2 should equal {r_fixed}, got {r_mid}"
)
assert math.isinf(divider_resistance(0.0, r_fixed)), "V=0 should return math.inf"
assert math.isinf(divider_resistance(-0.5, r_fixed)), "V<0 should return math.inf"
print("  PASS: units.adc_to_volts and divider_resistance behave correctly")

# =============================================================================
# Test 4: storage/replay.py — export_midi and ReplaySource
# =============================================================================
print()
events = [
    (0.0, "on", 60, 100),
    (0.25, "on", 64, 90),
    (0.5, "off", 60, 0),
    (0.75, "off", 64, 0),
    (1.0, "on", 67, 110),
    (1.25, "off", 67, 0),
]
expected_note_ons = [e for e in events if e[1] == "on"]

with tempfile.TemporaryDirectory() as tmpdir:
    midi_path = os.path.join(tmpdir, "out.mid")
    export_midi("", midi_path, events=events)
    with open(midi_path, "rb") as f:
        midi_bytes = f.read()
    assert midi_bytes.startswith(b"MThd"), "MIDI file must start with b'MThd'"
    note_ons = parse_midi_note_ons(midi_bytes)
    assert len(note_ons) == len(expected_note_ons), (
        f"Expected {len(expected_note_ons)} 0x90 note-on events, got {len(note_ons)}"
    )
    assert [(n, v) for _, n, v in note_ons] == [(60, 100), (64, 90), (67, 110)]
print("  PASS: export_midi writes valid MThd header and expected 0x90 note-on events")

with tempfile.TemporaryDirectory() as tmpdir:
    csv_path = os.path.join(tmpdir, "recording.csv")
    header = [
        "timestamp_ms", "Pressure",
        "Flex1", "Flex2", "Flex3", "Flex4",
        "AccelX", "AccelY", "AccelZ",
        "GyroX", "GyroY", "GyroZ",
    ]
    rows = [
        [0,   100, 10, 20, 30, 40, 0.0, 0.0, 1.0, 1.0, 2.0, 3.0],
        [5,   200, 11, 21, 31, 41, 0.1, 0.0, 1.0, 1.5, 2.5, 3.5],
        [10,  300, 12, 22, 32, 42, 0.2, 0.0, 1.0, 2.0, 3.0, 4.0],
        [15,  400, 13, 23, 33, 43, 0.3, 0.0, 1.0, 2.5, 3.5, 4.5],
    ]
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)

    src = ReplaySource(csv_path)
    assert src.connect() is True
    assert src.is_connected is True
    assert src.length == 4

    received = []
    attempts = 0
    while len(received) < 4 and attempts < 50:
        p = src.read_packet()
        if p is not None:
            received.append(p)
        attempts += 1
    assert len(received) == 4, f"Expected 4 replayed packets, got {len(received)}"
    assert [p["timestamp_ms"] for p in received] == [0, 5, 10, 15]
    assert [p["pressure"] for p in received] == [100, 200, 300, 400]
    assert received[2]["flex"] == [12, 22, 32, 42]

    # seek() jumps to the requested packet index
    src.seek(1)
    assert src.position == 1
    p_seek = src.read_packet()
    assert p_seek is not None and p_seek["timestamp_ms"] == 5 and p_seek["pressure"] == 200, (
        f"Expected packet index 1 after seek(1), got {p_seek}"
    )

    # set_paused(True) makes read_packet() return None
    src.set_paused(True)
    assert src.paused is True
    assert src.read_packet() is None, "Paused ReplaySource.read_packet() must return None"
    assert src.position == 2, "Paused read_packet() must not advance position"

    src.disconnect()
    assert src.is_connected is False
print("  PASS: ReplaySource replays packets in order, supports seek(), and honors pause")

print()
print("=" * 60)
print("All KNN, units, and replay tests passed.")
print("=" * 60)
