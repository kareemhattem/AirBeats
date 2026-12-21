# Phase 4 unit tests — run with: python tests/test_phase4.py
import sys, os
_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(_HERE, ".."))

import config
from music.mapping import MusicalMapping, SCALES, SCALE_NAMES

# These tests check the threshold logic one packet at a time, so turn off
# the startup guard and the 2-packet debounce (tested in test_note_guard.py).
config.NOTE_DEBOUNCE_PACKETS = 1
config.STARTUP_NOTE_GUARD_S  = 0.0

print("=" * 60)
print("Phase 4 Unit Tests — Musical Mapping")
print("=" * 60)

# =============================================================================
# Test 1: Scale definitions
# =============================================================================
print()
print("Available scales:", list(SCALES.keys()))
assert "pentatonic_minor" in SCALES
assert len(SCALES["pentatonic_minor"]) == 5
assert len(SCALES["major"]) == 7
print("  PASS: Scale definitions valid")

# =============================================================================
# Test 2: Note computation — fixed Fur Elise notes & scale mode
# =============================================================================
print()
m = MusicalMapping(scale_name="pentatonic_minor", root_note=60, base_octave=0)
m.print_summary()

# Default mode uses config.FINGER_NOTES_MIDI = [76, 75, 71, 69] (E5, D#5, B4, A4)
note0 = m._midi_note_for_finger(0, roll=0.0)
assert note0 == 76, f"Finger 0 should be E5 (76), got {note0}"
print(f"  Finger 0 (default): MIDI {note0} = {m._note_name(note0)}")

note1 = m._midi_note_for_finger(1, roll=0.0)
assert note1 == 75, f"Finger 1 should be D#5 (75), got {note1}"
print(f"  Finger 1 (default): MIDI {note1} = {m._note_name(note1)}")

note2 = m._midi_note_for_finger(2, roll=0.0)
assert note2 == 71, f"Finger 2 should be B4 (71), got {note2}"
print(f"  Finger 2 (default): MIDI {note2} = {m._note_name(note2)}")

note3 = m._midi_note_for_finger(3, roll=0.0)
assert note3 == 69, f"Finger 3 should be A4 (69), got {note3}"
print(f"  Finger 3 (default): MIDI {note3} = {m._note_name(note3)}")
print("  PASS: Fixed Fur Elise note mapping")

# In tilt-to-scale mode, fingers play degrees 5th, 4th, 2nd, root of the
# Fur Elise key: A minor -> E5 D5 B4 A4, C major -> G5 F5 D5 C5,
# F major -> C5 Bb4 G4 F4, D minor -> A4 G4 E4 D4
assert m.toggle_tilt_scales() is True
for scale, notes in [("a_minor", [76, 74, 71, 69]), ("c_major", [79, 77, 74, 72]),
                     ("f_major", [72, 70, 67, 65]), ("d_minor", [69, 67, 64, 62])]:
    m.set_scale(scale)
    got = [m._midi_note_for_finger(i, roll=0.0) for i in range(4)]
    assert got == notes, f"{scale}: expected {notes}, got {got}"
# The other scales still sit on ROOT_NOTE_MIDI (C4): pentatonic minor 5th..root
m.set_scale("pentatonic_minor")
assert [m._midi_note_for_finger(i, roll=0.0) for i in range(4)] == [70, 67, 63, 60]
assert m.toggle_tilt_scales() is False
print("  PASS: Fur Elise keys in tilt-to-scale mode")

# =============================================================================
# Test 3: Octave shift from roll (disabled)
# =============================================================================
print()
# Direct _roll_to_octave() helper still maps tilt angles to octave offsets
# Level hand → octave 0
assert m._roll_to_octave(0.0) == 0
# Tilt right 35° → octave +1
assert m._roll_to_octave(35.0) == 1
# Tilt right 65° → octave +2
assert m._roll_to_octave(65.0) == 2
# Tilt left 35° → octave -1
assert m._roll_to_octave(-35.0) == -1
# Tilt left 65° → octave -2
assert m._roll_to_octave(-65.0) == -2
print("  PASS: Roll-to-octave mapping")

# Tilt-to-octave is OFF: roll does not shift finger notes in _midi_note_for_finger
note_level = m._midi_note_for_finger(0, roll=0.0)
for r in (35.0, 80.0, -35.0, -80.0):
    note_tilted = m._midi_note_for_finger(0, roll=r)
    assert note_tilted == note_level, (
        f"Roll {r} should not change note (expected {note_level}, got {note_tilted})"
    )
print(f"  Roll 0/+35/+80/-35/-80 all give note={note_level}")

# Holding a bent finger while roll changes produces octave_shift=0 and no release/retrigger
m.reset()
p_roll = {"flex_pct": [0.6, 0.05, 0.05, 0.05], "pressure_pct": 0.5,
          "roll": 0.0, "pitch": 0.0, "motion_intensity": 0.0,
          "gesture_id": -1, "gesture_name": "UNKNOWN"}
res = m.update(p_roll)
assert res["octave_shift"] == 0
assert len(res["active_notes"]) == 1 and res["active_notes"][0]["midi_note"] == 76
for r in (35.0, 80.0, -80.0, 0.0):
    p_roll["roll"] = r
    res = m.update(p_roll)
    assert res["octave_shift"] == 0, f"Expected octave_shift=0 at roll={r}, got {res['octave_shift']}"
    assert res["active_notes"] == [], f"No retrigger expected at roll={r}, got {res['active_notes']}"
    assert res["released_notes"] == [], f"No release expected at roll={r}, got {res['released_notes']}"
    assert m._finger_note[0] == 76
print("  PASS: Tilt-to-octave disabled (roll keeps notes unchanged, no retrigger)")

# =============================================================================
# Test 4: Note triggering with hysteresis
# =============================================================================
print()
m.reset()

# Packet with all fingers extended → no notes
p = {"flex_pct": [0.05, 0.05, 0.05, 0.05], "pressure_pct": 0.5,
     "roll": 0, "pitch": 0, "motion_intensity": 0, "gesture_id": -1,
     "gesture_name": "UNKNOWN"}
result = m.update(p)
assert len(result["active_notes"]) == 0, "No notes should trigger when all extended"
print("  PASS: No notes when fingers extended")

# Bend finger 0 to 0.25 (below NOTE_ON_THRESHOLD=0.35) → still no notes
p["flex_pct"] = [0.25, 0.05, 0.05, 0.05]
result = m.update(p)
assert len(result["active_notes"]) == 0, "Should not trigger below 0.35"

# Bend finger 0 past NOTE_ON_THRESHOLD (0.35) → note ON
p["flex_pct"] = [0.40, 0.05, 0.05, 0.05]
result = m.update(p)
assert len(result["active_notes"]) == 1, f"Expected 1 note ON, got {len(result['active_notes'])}"
assert result["active_notes"][0]["finger"] == 0
assert result["active_notes"][0]["midi_note"] == 76
print(f"  Note ON: finger={result['active_notes'][0]['finger']} "
      f"note={result['active_notes'][0]['midi_note']} "
      f"vel={result['active_notes'][0]['velocity']}")
print("  PASS: Note triggers when finger crosses NOTE_ON_THRESHOLD (0.35)")

# Finger 0 stays at 0.25 (hysteresis band 0.15-0.35) → no new events
p["flex_pct"] = [0.25, 0.05, 0.05, 0.05]
result = m.update(p)
assert len(result["active_notes"]) == 0, "No new note events in hysteresis band"
assert len(result["released_notes"]) == 0, "Note should not release in hysteresis band"
print("  PASS: No events in hysteresis band (0.15-0.35)")

# Finger 0 straightens below NOTE_OFF_THRESHOLD (0.15) → note OFF
p["flex_pct"] = [0.10, 0.05, 0.05, 0.05]
result = m.update(p)
assert len(result["released_notes"]) == 1, f"Expected 1 note OFF, got {len(result['released_notes'])}"
assert result["released_notes"][0]["finger"] == 0
assert result["released_notes"][0]["midi_note"] == 76
print(f"  Note OFF: finger={result['released_notes'][0]['finger']}")
print("  PASS: Note releases when finger crosses NOTE_OFF_THRESHOLD (0.15)")

# =============================================================================
# Test 5: Velocity from pressure
# =============================================================================
print()
m.reset()

# High pressure → high velocity
p = {"flex_pct": [0.8, 0.05, 0.05, 0.05], "pressure_pct": 1.0,
     "roll": 0, "pitch": 0, "motion_intensity": 0, "gesture_id": -1,
     "gesture_name": "UNKNOWN"}
result = m.update(p)
vel_high = result["active_notes"][0]["velocity"]
assert vel_high == 127, f"Max pressure should give velocity 127, got {vel_high}"
print(f"  High pressure (100%) → velocity={vel_high}")

# Low pressure → lower velocity (but at least MIN_VELOCITY)
m.reset()
p["pressure_pct"] = 0.0
result = m.update(p)
vel_low = result["active_notes"][0]["velocity"]
assert vel_low >= 1, f"Min velocity should be >= 1, got {vel_low}"
assert vel_low < vel_high, f"Low pressure should give lower velocity"
print(f"  Low pressure (0%) → velocity={vel_low}")
print("  PASS: Pressure maps to velocity")

# =============================================================================
# Test 6: Pitch bend from pitch angle
# =============================================================================
print()
# Level → no bend
assert m._pitch_to_bend(0.0) == 0, "Level pitch should give 0 bend"
# Full forward → max positive bend
assert m._pitch_to_bend(45.0) == 8191, f"Pitch +45 should give +8191, got {m._pitch_to_bend(45.0)}"
# Full back → max negative bend
assert m._pitch_to_bend(-45.0) == -8191, f"Pitch -45 should give -8191, got {m._pitch_to_bend(-45.0)}"
# Clamped beyond range
assert m._pitch_to_bend(90.0) == 8191, "Pitch beyond range should clamp"
assert m._pitch_to_bend(-90.0) == -8191, "Pitch beyond range should clamp"
print("  PASS: Pitch angle maps to MIDI pitch bend")

# =============================================================================
# Test 7: Gesture-to-mode mapping
# =============================================================================
print()
m.reset()

# CLOSED_FIST no longer mutes: mode stays PLAY and all 4 fingers trigger notes
p = {"flex_pct": [0.9, 0.9, 0.9, 0.9], "pressure_pct": 0.0,
     "roll": 0, "pitch": 0, "motion_intensity": 0,
     "gesture_id": 1, "gesture_name": "CLOSED_FIST"}
result = m.update(p)
assert result["mode"] == "PLAY", f"CLOSED_FIST should keep PLAY, got {result['mode']}"
assert len(result["active_notes"]) == 4, (
    f"CLOSED_FIST should trigger 4 notes, got {len(result['active_notes'])}")
print("  PASS: CLOSED_FIST stays PLAY and plays all 4 notes")

# SHAKE → TREMOLO, OPEN_HAND → PLAY
p = {"flex_pct": [0.05, 0.05, 0.05, 0.05], "pressure_pct": 0.0,
     "roll": 0, "pitch": 0, "motion_intensity": 0,
     "gesture_id": 11, "gesture_name": "SHAKE"}
result = m.update(p)
assert result["mode"] == "TREMOLO", f"SHAKE should → TREMOLO, got {result['mode']}"

p = {"flex_pct": [0.05, 0.05, 0.05, 0.05], "pressure_pct": 0.0,
     "roll": 0, "pitch": 0, "motion_intensity": 0,
     "gesture_id": 0, "gesture_name": "OPEN_HAND"}
result = m.update(p)
assert result["mode"] == "PLAY", f"OPEN_HAND should → PLAY, got {result['mode']}"
print("  PASS: SHAKE → TREMOLO, OPEN_HAND → PLAY")

# Explicit MUTE mode still prevents note triggering
m.reset()
m._mode = "MUTE"
p = {"flex_pct": [0.8, 0.8, 0.8, 0.8], "pressure_pct": 0.5,
     "roll": 0, "pitch": 0, "motion_intensity": 0,
     "gesture_id": 1, "gesture_name": "CLOSED_FIST"}
result = m.update(p)
assert len(result["active_notes"]) == 0, "MUTE should prevent note triggers"
print("  PASS: MUTE mode blocks note triggers")

# =============================================================================
# Test 8: Scale cycling
# =============================================================================
print()
m = MusicalMapping()
assert m.scale_name == "a_minor"
s1 = m.cycle_scale()
assert s1 == "c_major"
s2 = m.cycle_scale()
assert s2 == "f_major"
print(f"  cycled: a_minor -> {s1} -> {s2}")
print("  PASS: Scale cycling works")

# =============================================================================
# Test 9: Modulation from motion intensity
# =============================================================================
print()
m.reset()
p = {"flex_pct": [0.05, 0.05, 0.05, 0.05], "pressure_pct": 0.0,
     "roll": 0, "pitch": 0, "motion_intensity": 1.0,
     "gesture_id": -1, "gesture_name": "UNKNOWN"}
result = m.update(p)
assert result["modulation"] == 127, f"Full motion → mod 127, got {result['modulation']}"
p["motion_intensity"] = 0.0
result = m.update(p)
assert result["modulation"] == 0, f"No motion → mod 0, got {result['modulation']}"
p["motion_intensity"] = 0.5
result = m.update(p)
assert 60 <= result["modulation"] <= 70, f"Half motion → mod ~63, got {result['modulation']}"
print("  PASS: Motion intensity maps to modulation")

# =============================================================================
# Test 10: Multiple fingers = chord
# =============================================================================
print()
m.reset()
p = {"flex_pct": [0.8, 0.8, 0.8, 0.8], "pressure_pct": 0.7,
     "roll": 0, "pitch": 0, "motion_intensity": 0,
     "gesture_id": -1, "gesture_name": "UNKNOWN"}
result = m.update(p)
assert len(result["active_notes"]) == 4, f"4 fingers bent → 4 notes, got {len(result['active_notes'])}"
notes = [n["midi_note"] for n in result["active_notes"]]
print(f"  Chord: {notes} = {[m._note_name(n) for n in notes]}")
print("  PASS: Multiple fingers trigger chord")

print()
print("=" * 60)
print("All Phase 4 tests passed.")
print("=" * 60)
