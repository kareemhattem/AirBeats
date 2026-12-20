# Unit tests for bend, scale, rail, calibration, and fast re-bend fixes.
# Run with: python tests/test_bend_fixes.py
import contextlib
import io
import os
import queue
import sys
import tempfile
import threading

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(_HERE, ".."))

import config
import main
from music.mapping import MusicalMapping
from music.synthesizer import INSTRUMENT_PRESETS, Synthesizer, Voice
from processing.calibration import Calibration, FlexCalibrationProfile

# These tests check the threshold logic one packet at a time, so turn off
# the startup guard and the 2-packet debounce (tested in test_note_guard.py).
config.NOTE_DEBOUNCE_PACKETS = 1
config.STARTUP_NOTE_GUARD_S  = 0.0

print("=" * 60)
print("Bend / Scale / Rail / Calibration / Synth Fix Tests")
print("=" * 60)


def _packet(flex_pct, roll=0.0, gesture_id=-1, gesture_name="UNKNOWN",
            pressure_pct=0.5):
    return {
        "flex_pct": list(flex_pct),
        "pressure_pct": pressure_pct,
        "roll": roll,
        "pitch": 0.0,
        "motion_intensity": 0.0,
        "gesture_id": gesture_id,
        "gesture_name": gesture_name,
    }


# =============================================================================
# 1. Fixed Fur Elise notes, disabled roll octave shift, base octave, and scale mode gating
# =============================================================================
print()
assert config.FINGER_NOTES_MIDI == [76, 75, 71, 69], (
    f"Expected [76, 75, 71, 69], got {config.FINGER_NOTES_MIDI}"
)

m = MusicalMapping()
notes = [m._midi_note_for_finger(i, roll=0.0) for i in range(4)]
assert notes == [76, 75, 71, 69], f"Expected [76, 75, 71, 69], got {notes}"
assert [m._note_name(n) for n in notes] == ["E5", "D#5", "B4", "A4"]

# Changing scale outside tilt mode must NOT change fixed Fur Elise notes
m.set_scale("major")
assert [m._midi_note_for_finger(i, roll=0.0) for i in range(4)] == [76, 75, 71, 69]

# Tilt-to-octave is OFF: roll does not change fixed notes at any angle
for r in (0.0, 35.0, 65.0, 80.0, -35.0, -65.0, -80.0):
    got = [m._midi_note_for_finger(i, roll=r) for i in range(4)]
    assert got == [76, 75, 71, 69], f"roll={r}: expected [76, 75, 71, 69], got {got}"

# Holding a bent finger while roll changes produces octave_shift=0 and no release/retrigger
m_hold = MusicalMapping()
res_start = m_hold.update(_packet([0.5, 0.0, 0.0, 0.0], roll=0.0))
assert res_start["octave_shift"] == 0
assert [n["midi_note"] for n in res_start["active_notes"]] == [76]
for r in (35.0, 80.0, -80.0, 0.0):
    res_tilt = m_hold.update(_packet([0.5, 0.0, 0.0, 0.0], roll=r))
    assert res_tilt["octave_shift"] == 0, f"roll={r}: expected octave_shift=0, got {res_tilt['octave_shift']}"
    assert res_tilt["released_notes"] == [], f"roll={r}: unexpected release {res_tilt['released_notes']}"
    assert res_tilt["active_notes"] == [], f"roll={r}: unexpected retrigger {res_tilt['active_notes']}"
    assert m_hold._finger_note[0] == 76

# Base octave shift still applies to fixed notes (and ignores roll)
m_oct = MusicalMapping(base_octave=1)
assert [m_oct._midi_note_for_finger(i, roll=0.0) for i in range(4)] == [88, 87, 83, 81]
assert [m_oct._midi_note_for_finger(i, roll=35.0) for i in range(4)] == [88, 87, 83, 81]

# Scales are used only in tilt-to-scale mode (and roll still does not shift octave)
m.set_scale("pentatonic_minor")
assert m.toggle_tilt_scales() is True
assert [m._midi_note_for_finger(i, roll=0.0) for i in range(4)] == [60, 63, 65, 67]
assert [m._midi_note_for_finger(i, roll=80.0) for i in range(4)] == [60, 63, 65, 67]
print("  PASS: 1. Fur Elise fixed notes, disabled roll octave shift, base octave, and tilt-only scales")


# =============================================================================
# 2. Note-on / note-off thresholds (0.35 / 0.15, not gesture 0.7 / 0.3)
# =============================================================================
print()
assert config.NOTE_ON_THRESHOLD == 0.35
assert config.NOTE_OFF_THRESHOLD == 0.15

m = MusicalMapping()
# Just below 0.35 -> no note
res = m.update(_packet([0.34, 0.0, 0.0, 0.0]))
assert res["active_notes"] == [], f"0.34 should not trigger, got {res['active_notes']}"

# At 0.35 (well below gesture close threshold 0.7) -> note ON
res = m.update(_packet([0.35, 0.0, 0.0, 0.0]))
assert len(res["active_notes"]) == 1
assert res["active_notes"][0]["midi_note"] == 76

# Drop below gesture open threshold (0.3) to 0.25 and 0.16 -> still held!
for val in (0.25, 0.16):
    res = m.update(_packet([val, 0.0, 0.0, 0.0]))
    assert res["released_notes"] == [], f"Note should stay held at {val}"
    assert m._finger_active[0] is True

# Drop to 0.15 -> note OFF
res = m.update(_packet([0.15, 0.0, 0.0, 0.0]))
assert res["released_notes"] == [{"finger": 0, "midi_note": 76}]
assert m._finger_active[0] is False
print("  PASS: 2. NOTE_ON_THRESHOLD (0.35) and NOTE_OFF_THRESHOLD (0.15)")


# =============================================================================
# 3. CLOSED_FIST (gesture_id 1) no longer mutes
# =============================================================================
print()
m = MusicalMapping()
res = m.update(_packet([0.9, 0.9, 0.9, 0.9], gesture_id=1, gesture_name="CLOSED_FIST"))
assert res["mode"] == "PLAY", f"Expected mode PLAY, got {res['mode']}"
assert len(res["active_notes"]) == 4, (
    f"Expected 4 notes on CLOSED_FIST, got {res['active_notes']}"
)
assert [n["midi_note"] for n in res["active_notes"]] == [76, 75, 71, 69]
print("  PASS: 3. CLOSED_FIST plays 4 notes and keeps mode PLAY")


# =============================================================================
# 4. Tilt-to-scale mode: zones, hysteresis (5 deg), and roll octave disabled
# =============================================================================
print()
m = MusicalMapping()
assert m.tilt_scales is False
assert m.toggle_tilt_scales() is True
assert m.tilt_scales is True

# Zone centres: -60 -> natural_minor, -30 -> pentatonic_minor, 0 -> major,
# +30 -> pentatonic_major, +60+ -> blues
for roll, expected_scale in [
    (0.0, "major"),
    (30.0, "pentatonic_major"),
    (60.0, "blues"),
    (90.0, "blues"),
    (-30.0, "pentatonic_minor"),
    (-60.0, "natural_minor"),
    (-90.0, "natural_minor"),
]:
    m2 = MusicalMapping()
    m2.toggle_tilt_scales()
    res = m2.update(_packet([0.0, 0.0, 0.0, 0.0], roll=roll))
    assert res["scale"] == expected_scale, (
        f"roll={roll}: expected {expected_scale}, got {res['scale']}"
    )
    assert res["octave_shift"] == 0, (
        f"Roll octave shift must be disabled in tilt mode (roll={roll}, got {res['octave_shift']})"
    )

# Hysteresis at zone edges (zone width 30 -> edge at +/-15, hysteresis 5 -> switch at +/-20)
m = MusicalMapping()
m.toggle_tilt_scales()
assert m.update(_packet([0.0]*4, roll=0.0))["scale"] == "major"
assert m.update(_packet([0.0]*4, roll=18.0))["scale"] == "major"        # < 15 + 5
assert m.update(_packet([0.0]*4, roll=20.5))["scale"] == "pentatonic_major"
assert m.update(_packet([0.0]*4, roll=12.0))["scale"] == "pentatonic_major"  # within 5 deg of edge 15
assert m.update(_packet([0.0]*4, roll=9.5))["scale"] == "major"

# Roll octave shift disabled when tilting with a bent finger in tilt mode
m = MusicalMapping()
m.toggle_tilt_scales()
res = m.update(_packet([0.5, 0.0, 0.0, 0.0], roll=65.0))
assert res["scale"] == "blues"
assert res["octave_shift"] == 0
assert res["active_notes"][0]["midi_note"] == 60  # root C4, not +2 octaves

assert m.toggle_tilt_scales() is False
assert m.tilt_scales is False
print("  PASS: 4. Tilt-to-scale zones, 5 deg hysteresis, and disabled roll octave shift")


# =============================================================================
# 5. Note-off releases exact MIDI note started (_finger_note) across changes
# =============================================================================
print()
# Case A: scale changes in tilt mode while finger is bent
m = MusicalMapping()
m.toggle_tilt_scales()
res_on = m.update(_packet([0.0, 0.5, 0.0, 0.0], roll=0.0))  # major, degree 1 -> D4 (62)
assert res_on["active_notes"] == [{"finger": 1, "midi_note": 62, "velocity": res_on["active_notes"][0]["velocity"]}]
assert m._finger_note[1] == 62

# Tilt into pentatonic_minor (degree 1 would be Eb4 = 63) while finger 1 stays bent
res_tilt = m.update(_packet([0.0, 0.5, 0.0, 0.0], roll=-30.0))
assert res_tilt["scale"] == "pentatonic_minor"
assert res_tilt["released_notes"] == []
assert m._finger_note[1] == 62

# Release finger 1 -> must release 62, not 63
res_off = m.update(_packet([0.0, 0.05, 0.0, 0.0], roll=-30.0))
assert res_off["released_notes"] == [{"finger": 1, "midi_note": 62}]
assert m._finger_note[1] is None

# Case B: base_octave changes while finger is bent
m = MusicalMapping()
m.update(_packet([0.5, 0.0, 0.0, 0.0], roll=0.0))
assert m._finger_note[0] == 76
m.set_base_octave(1)
res_off = m.update(_packet([0.05, 0.0, 0.0, 0.0], roll=0.0))
assert res_off["released_notes"] == [{"finger": 0, "midi_note": 76}]
assert m._finger_note[0] is None
print("  PASS: 5. Note-off releases exact _finger_note despite scale/octave change")


# =============================================================================
# 6. FlexCalibrationProfile.to_percent returns 0.0 at ADC rails
# =============================================================================
print()
assert config.FLEX_RAIL_MARGIN_ADC == 5
p_inc = FlexCalibrationProfile(name="Inc", straight_adc=300.0, bent_adc=400.0,
                               is_calibrated=True)
p_dec = FlexCalibrationProfile(name="Dec", straight_adc=300.0, bent_adc=200.0,
                               is_calibrated=True)

for prof in (p_inc, p_dec):
    for rail_val in (0, 5, 1018, 1023):
        pct = prof.to_percent(rail_val)
        assert pct == 0.0, f"{prof.name} at rail {rail_val} should be 0.0, got {pct}"

# Just outside the rail margin should still clamp normally to 1.0
assert p_inc.to_percent(1017) == 1.0
assert p_dec.to_percent(6) == 1.0
assert abs(p_inc.to_percent(350) - 0.5) < 1e-6
assert abs(p_dec.to_percent(250) - 0.5) < 1e-6
print("  PASS: 6. FlexCalibrationProfile.to_percent treats rail readings as 0.0")


# =============================================================================
# 7. CalibrationSession (calib_sink, zero samples, rail rejection, cancel)
#    and AcquisitionThread.run appending list(raw["flex"]) to calib_sink
# =============================================================================
print()

class _FakeAcq:
    def __init__(self):
        self.last_processed = {"flex": [999, 999, 999, 999]}
        self.calib_sink = None
        self.current_flex = [310, 300, 320, 305]

    def push_sample(self):
        if self.calib_sink is not None:
            self.calib_sink.append(list(self.current_flex))


class _FakeDashboard:
    def __init__(self):
        self.pending = []

    def schedule_callback(self, delay_ms, fn):
        self.pending.append((delay_ms, fn))


def _drive_collection(dash, acq, n_samples):
    for i in range(max(len(dash.pending), n_samples)):
        if i < n_samples:
            acq.push_sample()
        if dash.pending:
            _, fn = dash.pending.pop(0)
            fn()
    while dash.pending:
        _, fn = dash.pending.pop(0)
        fn()


orig_cal_file = config.CALIBRATION_FILE
orig_ticks = main.CalibrationSession.COLLECT_TICKS
tmp_cal = tempfile.mktemp(suffix=".json")
try:
    config.CALIBRATION_FILE = tmp_cal
    main.CalibrationSession.COLLECT_TICKS = 4

    # 7a. Samples come from calib_sink, NOT last_processed
    cal = Calibration()
    acq = _FakeAcq()
    dash = _FakeDashboard()
    sess = main.CalibrationSession(cal, acq, dash)
    assert sess.start() is True
    acq.current_flex = [310, 300, 320, 305]
    sess.handle_command("")  # COLLECT_STRAIGHT for sensor 0
    assert acq.calib_sink is not None
    _drive_collection(dash, acq, n_samples=4)
    assert sess.state == main.CalibrationSession.PROMPT_BENT
    assert sess._straight_val == 310.0, f"Expected 310.0 from calib_sink, got {sess._straight_val}"
    assert acq.calib_sink is None

    # 7b. Zero samples -> message printed, returns to same prompt state
    buf = io.StringIO()
    sess.handle_command("")  # COLLECT_BENT for sensor 0
    assert sess.state == main.CalibrationSession.COLLECT_BENT
    with contextlib.redirect_stdout(buf):
        _drive_collection(dash, acq, n_samples=0)
    assert "No readings arrived" in buf.getvalue()
    assert sess.state == main.CalibrationSession.PROMPT_BENT, (
        f"Expected PROMPT_BENT retry, got {sess.state}"
    )
    assert acq.calib_sink is None

    # 7c. Cancel during collection clears calib_sink and leaves profiles intact
    orig_s0 = (cal.flex[0].straight_adc, cal.flex[0].bent_adc)
    sess.handle_command("")  # COLLECT_BENT again
    assert acq.calib_sink is not None
    sess.handle_command("x")
    assert sess.state == main.CalibrationSession.IDLE
    assert acq.calib_sink is None
    assert (cal.flex[0].straight_adc, cal.flex[0].bent_adc) == orig_s0

    # 7d. Nothing is ever rejected. A pose that reads only rail values (loose
    #     wire the whole time) asks again; small ranges are saved as measured.
    cal_rail = Calibration()
    acq_r = _FakeAcq()
    dash_r = _FakeDashboard()
    sess_r = main.CalibrationSession(cal_rail, acq_r, dash_r)
    sess_r.start()

    def _pose(vals, n=4):
        acq_r.current_flex = vals
        sess_r.handle_command("")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            _drive_collection(dash_r, acq_r, n_samples=n)
        return buf.getvalue()

    out = _pose([3, 300, 320, 305])                      # sensor 0 straight: all rail
    assert "loose" in out, out
    assert sess_r.state == main.CalibrationSession.PROMPT_STRAIGHT
    _pose([310, 300, 320, 305])                          # wire fixed: measured
    _pose([380, 300, 320, 305])
    _pose([310, 300, 320, 305])                          # sensor 1
    out = _pose([310, 1020, 320, 305])                   # bent: all rail -> retry
    assert sess_r.state == main.CalibrationSession.PROMPT_BENT
    _pose([310, 270, 320, 305])
    _pose([310, 300, 320, 305]); _pose([310, 300, 321, 305])   # sensor 2: range 1
    _pose([310, 300, 320, 305]); _pose([310, 300, 320, 360])   # sensor 3
    assert sess_r.state == main.CalibrationSession.CONFIRM
    sess_r.handle_command("")  # save
    expected = [(310.0, 380.0), (300.0, 270.0), (320.0, 321.0), (305.0, 360.0)]
    for i, (st, bt) in enumerate(expected):
        f = cal_rail.flex[i]
        assert f.is_calibrated, f"Flex{i+1} must be used, never turned off"
        assert (f.straight_adc, f.bent_adc) == (st, bt), (i, f)
finally:
    config.CALIBRATION_FILE = orig_cal_file
    main.CalibrationSession.COLLECT_TICKS = orig_ticks
    if os.path.exists(tmp_cal):
        os.unlink(tmp_cal)

# 7e. AcquisitionThread.run appends list(raw["flex"]) to calib_sink when not None
stop_evt = threading.Event()
raw_pkt_1 = {"flex": [311, 295, 322, 318], "pressure": 0, "timestamp_ms": 1}
raw_pkt_2 = {"flex": [312, 296, 323, 319], "pressure": 0, "timestamp_ms": 2}

class _FakeReader:
    is_connected = True   # the thread reconnects when this is False

    def __init__(self):
        self.calls = 0

    def read_packet(self):
        self.calls += 1
        if self.calls == 1:
            return raw_pkt_1
        if self.calls == 2:
            stop_evt.set()
            return raw_pkt_2
        return None

class _NoopLogger:
    def log(self, _):
        pass

class _NoopProcessor:
    def process(self, raw):
        return dict(raw)

class _NoopFusion:
    def update(self, _):
        return {}

class _NoopRecog:
    def update(self, _):
        return {"id": -1, "name": "UNKNOWN", "confidence": 0.0}

class _NoopMapping:
    def update(self, _):
        return {}

class _NoopMidi:
    def update(self, _):
        pass

acq_thr = main.AcquisitionThread(
    reader=_FakeReader(),
    logger=_NoopLogger(),
    processor=_NoopProcessor(),
    fusion=_NoopFusion(),
    recognizer=_NoopRecog(),
    mapping=_NoopMapping(),
    midi_engine=_NoopMidi(),
    packet_queue=queue.Queue(maxsize=10),
    stop_event=stop_evt,
)
sink = []
acq_thr.calib_sink = sink
acq_thr.run()
assert sink == [[311, 295, 322, 318], [312, 296, 323, 319]], f"Unexpected sink: {sink}"
# Verify list(raw["flex"]) copied the list instead of aliasing raw_pkt_1["flex"]
raw_pkt_1["flex"][0] = 0
assert sink[0][0] == 311, "calib_sink should hold a copy of raw['flex']"
print("  PASS: 7. CalibrationSession & AcquisitionThread.calib_sink")


# =============================================================================
# 8. Voice.note_off sets _released=True; Synthesizer fast re-bend releases newer voice
# =============================================================================
print()
v = Voice(midi_note=76, velocity=100, instrument=INSTRUMENT_PRESETS["piano"], fs=44100)
assert v._released is False
v.note_off()
assert v._released is True
assert v._env_phase == "release"

# Construct Synthesizer without calling start() (no audio device opened)
synth = Synthesizer()
synth.note_on(76, 100)
synth.note_off(76)
synth.note_on(76, 100)
synth.note_off(76)

with synth._lock:
    voices_76 = [voice for voice in synth._voices if voice.midi_note == 76]
    assert len(voices_76) == 2, f"Expected 2 voices for fast re-bend, got {len(voices_76)}"
    assert all(voice._released for voice in voices_76), (
        "Both old and new voices must be marked _released=True after fast re-bend note_off"
    )
    assert all(voice._env_phase == "release" for voice in voices_76), (
        "Both old and new voices must enter release phase"
    )
assert synth.active_note_count == 0
print("  PASS: 8. Voice.note_off sets _released=True and fast re-bend releases newer voice")

print()
print("=" * 60)
print("All bend fix tests passed.")
print("=" * 60)
