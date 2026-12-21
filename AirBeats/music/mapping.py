# =============================================================================
# AirBeats — Musical Mapping
# music/mapping.py
#
# Converts the processed + fused sensor state into musical control events.
#
# This module does NOT generate sound. It produces a MusicalState dict that
# describes what notes should be playing, at what velocity, with what pitch
# bend and modulation. Phase 5 (Sound Generation) consumes this output.
#
# ─────────────────────────────────────────────────────────────────────────────
# Mapping overview
# ─────────────────────────────────────────────────────────────────────────────
#
# Sensor          →  Musical parameter        →  Range / unit
# ────────────────┼──────────────────────────┼─────────────────────────────
# Flex 1 (finger) →  Note trigger            →  E5  (5th of the key in tilt mode)
# Flex 2          →  Note trigger            →  D#5 (4th of the key in tilt mode)
# Flex 3          →  Note trigger            →  B4  (2nd of the key in tilt mode)
# Flex 4          →  Note trigger            →  A4  (root of the key in tilt mode)
#   Notes come from config.FINGER_NOTES_MIDI (Fur Elise). In tilt-to-scale
#   mode ('g'), roll picks one of the keys Fur Elise uses (A minor, C major,
#   F major, D minor) and the fingers play config.FINGER_SCALE_DEGREES in it.
# Pressure        →  Velocity (loudness)      →  0–127 (MIDI velocity)
# Roll            →  Octave shift (OFF for    →  -2 to +2 octaves from base
#                    now) / scale in 'g' mode
# Pitch           →  Pitch bend               →  -8192 to +8191 (MIDI bend)
# Gesture         →  Performance mode         →  PLAY / TREMOLO
# Motion intensity→  Modulation depth        →  0–127 (MIDI CC 1)
#
# ─────────────────────────────────────────────────────────────────────────────
# Note triggering with hysteresis
# ─────────────────────────────────────────────────────────────────────────────
# Each finger has two thresholds:
#   trigger_on  = NOTE_ON_THRESHOLD  (0.35) — bend past this → note ON
#   trigger_off = NOTE_OFF_THRESHOLD (0.15) — straighten past this → note OFF
# The gap between 0.15 and 0.35 is the hysteresis band. It prevents rapid
# on/off oscillation when the finger is at a borderline position.
# =============================================================================

import config


# =============================================================================
# Scales
# =============================================================================
# Each scale is defined as a list of semitone offsets from the root note.
# The root note is a MIDI note number (e.g. 60 = middle C).
#
# Pentatonic minor:  [0, 3, 5, 7, 10] — no semitones, always sounds good
# Major:            [0, 2, 4, 5, 7, 9, 11] — the "happy" scale
# Natural minor:     [0, 2, 3, 5, 7, 8, 10, 12] — the "sad" scale
#
# We repeat each scale pattern across the full MIDI range (0-127) so any
# scale degree index maps to a valid MIDI note number.

SCALES = {
    "pentatonic_minor": [0, 3, 5, 7, 10],
    "pentatonic_major": [0, 2, 4, 7, 9],
    "major":            [0, 2, 4, 5, 7, 9, 11],
    "natural_minor":    [0, 2, 3, 5, 7, 8, 10],
    "blues":            [0, 3, 5, 6, 7, 10],
    # The keys of Fur Elise. Unlike the scales above (built on ROOT_NOTE_MIDI),
    # each has its own root note (SCALE_ROOTS), so it sounds in that key.
    "a_minor":          [0, 2, 3, 5, 7, 8, 11],   # A harmonic minor (G#): main theme
    "c_major":          [0, 2, 4, 5, 7, 9, 11],   # second section
    "f_major":          [0, 2, 4, 5, 7, 9, 11],   # second section
    "d_minor":          [0, 2, 3, 5, 7, 8, 11],   # D harmonic minor (C#): third section
}

# Root MIDI note of the keyed scales: A4, C5, F4, D4 keep every key in the
# range the piece is played in.
SCALE_ROOTS = {"a_minor": 69, "c_major": 72, "f_major": 65, "d_minor": 62}

SCALE_NAMES = list(SCALES.keys())

# Default scale order for the cycle keyboard command
_SCALE_CYCLE = ["a_minor", "c_major", "f_major", "d_minor"]


# =============================================================================
# Musical mapping engine
# =============================================================================

class MusicalMapping:
    """
    Maps sensor state to musical control events.

    Usage:
        mapping = MusicalMapping()
        # Optionally change scale/octave at runtime:
        mapping.set_scale("major")
        mapping.set_base_octave(5)

        # In the acquisition loop, after fusion + gesture recognition:
        musical_state = mapping.update(processed_packet)
        processed_packet["musical_state"] = musical_state
    """

    def __init__(self,
                 scale_name: str = None,
                 root_note: int = None,
                 base_octave: int = None):
        """
        Parameters
        ----------
        scale_name : str
            Name of the scale (see SCALES dict). Default from config.
        root_note : int
            MIDI note number of the root (0-127). 60 = middle C.
            Default from config.
        base_octave : int
            Octave offset applied to all notes (0 = root octave).
            Default from config.
        """
        self._scale_name  = scale_name  or config.DEFAULT_SCALE
        self._root_note   = root_note  if root_note is not None else config.ROOT_NOTE_MIDI
        self._base_octave  = base_octave if base_octave is not None else config.BASE_OCTAVE
        self._scale_pattern = SCALES[self._scale_name]

        # Finger-to-scale-degree mapping
        # Each flex sensor index maps to a position in the scale.
        # Index 0 = degree 0 (root), index 1 = degree 1, etc.
        self._finger_degrees = list(config.FINGER_SCALE_DEGREES)

        # Hysteresis state: track which fingers are currently "on"
        self._finger_active = [False, False, False, False]

        # Velocity captured at note-on time (held until note-off)
        self._finger_velocity = [0, 0, 0, 0]

        # MIDI note each finger started. Note-off releases exactly this note,
        # so a scale or octave change while a finger is bent cannot leave
        # the old note sounding.
        self._finger_note = [None, None, None, None]

        # Debounce: how many packets in a row each finger has been past the
        # ON threshold (while off) or below the OFF threshold (while on).
        self._on_count  = [0, 0, 0, 0]
        self._off_count = [0, 0, 0, 0]

        # Startup guard: no note may start during the first packets after
        # connecting, while filters and sensor readings settle.
        self._packets_seen = 0
        self._guard_packets = int(config.STARTUP_NOTE_GUARD_S
                                  * config.SAMPLE_RATE_HZ)

        # Tilt-to-scale mode ('g'): roll picks the scale from TILT_SCALES.
        self._tilt_scales = False
        self._tilt_zone   = None

        # Previous octave for change detection
        self._prev_octave_shift = 0

        # Pitch bend smoothing
        self._pitch_bend = 0   # MIDI pitch bend range: -8192 to +8191

        # Performance mode
        self._mode = "PLAY"

        # Optional KNN note gate (gesture_recognition/note_knn.py). When set
        # and trained, a note starts only if the KNN agrees the finger is
        # really being played. knn_probs holds the last P(play) per finger.
        self.note_gate = None
        self.knn_probs = None

        # Scale cycle index for keyboard cycling
        self._scale_index = _SCALE_CYCLE.index(self._scale_name) \
            if self._scale_name in _SCALE_CYCLE else 0

    # -------------------------------------------------------------------------
    # Configuration
    # -------------------------------------------------------------------------

    @property
    def scale_name(self) -> str:
        return self._scale_name

    @property
    def root_note(self) -> int:
        return self._root_note

    @property
    def base_octave(self) -> int:
        return self._base_octave

    def set_scale(self, scale_name: str):
        if scale_name in SCALES:
            self._scale_name = scale_name
            self._scale_pattern = SCALES[scale_name]
            print(f"[Mapping] Scale: {scale_name} ({len(self._scale_pattern)} notes)")

    def set_root_note(self, midi_note: int):
        self._root_note = max(0, min(127, int(midi_note)))
        print(f"[Mapping] Root note: {self._root_note} (MIDI)")

    def set_base_octave(self, octave: int):
        self._base_octave = max(0, min(8, int(octave)))
        print(f"[Mapping] Base octave: {self._base_octave}")

    def cycle_scale(self) -> str:
        """Advance to the next scale in the cycle. Returns the new scale name."""
        self._scale_index = (self._scale_index + 1) % len(_SCALE_CYCLE)
        new_name = _SCALE_CYCLE[self._scale_index]
        self.set_scale(new_name)
        return new_name

    @property
    def tilt_scales(self) -> bool:
        return self._tilt_scales

    def toggle_tilt_scales(self) -> bool:
        """Turn tilt-to-scale mode on or off. Returns the new state."""
        self._tilt_scales = not self._tilt_scales
        self._tilt_zone = None
        return self._tilt_scales

    def _update_tilt_scale(self, roll: float):
        """Pick the scale from the roll angle (tilt-to-scale mode only)."""
        n = len(config.TILT_SCALES)
        width = config.TILT_SCALE_ZONE_DEG
        # Zone centres are spaced `width` apart, with the middle zone level.
        def zone_for(angle):
            z = int(round(angle / width)) + n // 2
            return max(0, min(n - 1, z))
        zone = zone_for(roll)
        if self._tilt_zone is not None and zone != self._tilt_zone:
            # Hysteresis: only leave the current zone after tilting
            # TILT_SCALE_HYSTERESIS_DEG past its edge.
            centre = (self._tilt_zone - n // 2) * width
            if abs(roll - centre) < width / 2 + config.TILT_SCALE_HYSTERESIS_DEG:
                zone = self._tilt_zone
        if zone != self._tilt_zone:
            self._tilt_zone = zone
            self.set_scale(config.TILT_SCALES[zone])

    def restart_guard(self):
        """Block new notes again for STARTUP_NOTE_GUARD_S (after a reconnect)."""
        self._packets_seen = 0

    def reset(self):
        """Clear all note states (e.g. when switching scales)."""
        self._finger_active   = [False, False, False, False]
        self._finger_velocity  = [0, 0, 0, 0]
        self._finger_note      = [None, None, None, None]
        self._on_count         = [0, 0, 0, 0]
        self._off_count        = [0, 0, 0, 0]
        self._prev_octave_shift = 0
        self._pitch_bend       = 0
        self._mode              = "PLAY"

    # -------------------------------------------------------------------------
    # Core mapping logic
    # -------------------------------------------------------------------------

    def update(self, packet: dict) -> dict:
        """
        Map one processed packet to a MusicalState dict.

        Returns:
        {
            "active_notes":  [{"finger": 0, "midi_note": 60, "velocity": 100}, ...],
            "released_notes": [{"finger": 0, "midi_note": 60}, ...],
            "pitch_bend":     int (-8192 to +8191, 0 = no bend),
            "modulation":     int (0-127, MIDI CC 1),
            "octave_shift":   int (current octave offset from base),
            "mode":           str ("PLAY" / "MUTE" / "TREMOLO"),
            "scale":          str (current scale name),
            "root_midi":      int (root note MIDI number),
        }
        """
        flex_pct     = packet.get("flex_pct") or [0, 0, 0, 0]
        pressure_pct  = packet.get("pressure_pct", 0.0)
        roll          = packet.get("roll", 0.0)
        pitch         = packet.get("pitch", 0.0)
        motion        = packet.get("motion_intensity", 0.0)
        gesture_id    = packet.get("gesture_id", -1)
        gesture_name  = packet.get("gesture_name", "UNKNOWN")

        active_notes   = []
        released_notes = []

        # --- 1. Performance mode from gesture ---
        prev_mode = self._mode
        self._mode = self._gesture_to_mode(gesture_id, gesture_name)

        if self._tilt_scales:
            self._update_tilt_scale(roll)

        # --- 2. Note triggering with hysteresis + debounce ---
        # A finger must be past a threshold for NOTE_DEBOUNCE_PACKETS packets
        # in a row before its state changes. One noisy reading of a few ADC
        # counts therefore cannot start or stop a note.
        self._packets_seen += 1
        in_guard = self._packets_seen <= self._guard_packets
        need = max(1, config.NOTE_DEBOUNCE_PACKETS)

        gate = self.note_gate
        probs = None
        if gate is not None and config.KNN_ENABLED and gate.trained:
            probs = gate.predict_proba(list(flex_pct)[:4])
        self.knn_probs = probs

        if self._mode != "MUTE":
            for i in range(4):
                bend = flex_pct[i] if i < len(flex_pct) else 0.0
                knn_ok = probs is None or probs[i] >= config.KNN_PLAY_PROBABILITY

                if not self._finger_active[i]:
                    self._off_count[i] = 0
                    if bend >= config.NOTE_ON_THRESHOLD and not in_guard and knn_ok:
                        self._on_count[i] += 1
                    else:
                        self._on_count[i] = 0
                    start = self._on_count[i] >= need
                    stop  = False
                else:
                    self._on_count[i] = 0
                    if bend <= config.NOTE_OFF_THRESHOLD:
                        self._off_count[i] += 1
                    else:
                        self._off_count[i] = 0
                    start = False
                    stop  = self._off_count[i] >= need

                if start:
                    # Note ON
                    self._finger_active[i]  = True
                    velocity = self._pressure_to_velocity(pressure_pct)
                    self._finger_velocity[i] = velocity
                    midi_note = self._midi_note_for_finger(i, roll)
                    self._finger_note[i] = midi_note
                    active_notes.append({
                        "finger": i,
                        "midi_note": midi_note,
                        "velocity": velocity,
                    })

                elif stop:
                    # Note OFF: release the note this finger started
                    self._finger_active[i] = False
                    midi_note = self._finger_note[i]
                    self._finger_note[i] = None
                    released_notes.append({
                        "finger": i,
                        "midi_note": midi_note,
                    })

        # --- 3. Octave shift from roll ---
        # Tilt-to-octave is turned OFF for now (it moved Fur Elise notes up or
        # down an octave whenever the hand tilted past 30 degrees).
        # To turn it back on, swap the next two lines:
        # octave_shift = 0 if self._tilt_scales else self._roll_to_octave(roll)
        octave_shift = 0
        if octave_shift != self._prev_octave_shift:
            # Octave changed — need to retrigger active notes at new octave
            # Release current notes first
            for i in range(4):
                if self._finger_active[i]:
                    released_notes.append({"finger": i,
                                           "midi_note": self._finger_note[i]})
            # Retrigger at new octave
            for i in range(4):
                if self._finger_active[i]:
                    new_note = self._midi_note_for_finger(i, roll)
                    self._finger_note[i] = new_note
                    active_notes.append({
                        "finger": i,
                        "midi_note": new_note,
                        "velocity": self._finger_velocity[i],
                    })
            self._prev_octave_shift = octave_shift
        self._prev_roll_for_octave = roll

        # --- 4. Pitch bend from pitch angle ---
        self._pitch_bend = self._pitch_to_bend(pitch)

        # --- 5. Modulation from motion intensity ---
        modulation = int(motion * 127)
        modulation = max(0, min(127, modulation))

        return {
            "active_notes":   active_notes,
            "released_notes": released_notes,
            "pitch_bend":     self._pitch_bend,
            "modulation":     modulation,
            "octave_shift":   octave_shift,
            "mode":           self._mode,
            "scale":          self._scale_name,
            "root_midi":      self._root_note,
            "held_notes":     [n for n in self._finger_note if n is not None],
            "knn_probs":      None if probs is None else [float(p) for p in probs],
        }

    # -------------------------------------------------------------------------
    # Internal mapping functions
    # -------------------------------------------------------------------------

    def _midi_note_for_finger(self, finger_index: int, roll: float) -> int:
        """
        Compute the MIDI note number for a finger's scale degree,
        accounting for the current octave shift from roll.

        Formula:
          degree = self._finger_degrees[finger_index]
          semitones_from_root = degree (index into scale pattern)
          octave_offset = base_octave * 12 + octave_shift_from_roll * 12
          midi_note = root_note + octave_offset + scale_pattern[degree % len(pattern)]
                      + 12 * (degree // len(pattern))
        """
        # Octave shift from roll (off in tilt-to-scale mode: roll picks
        # the scale there instead)
        # Tilt-to-octave is turned OFF for now (it moved Fur Elise notes up or
        # down an octave whenever the hand tilted past 30 degrees).
        # To turn it back on, swap the next two lines:
        # octave_shift = 0 if self._tilt_scales else self._roll_to_octave(roll)
        octave_shift = 0

        if config.FINGER_NOTES_MIDI and not self._tilt_scales:
            midi = (config.FINGER_NOTES_MIDI[finger_index]
                    + (self._base_octave + octave_shift) * 12)
            return max(0, min(127, midi))

        degree = self._finger_degrees[finger_index]
        pattern = self._scale_pattern
        pattern_len = len(pattern)

        # Which octave within the scale this degree falls in
        scale_octave = degree // pattern_len
        index_in_pattern = degree % pattern_len
        semitones = pattern[index_in_pattern] + 12 * scale_octave

        total_octave = self._base_octave + octave_shift
        root = SCALE_ROOTS.get(self._scale_name, self._root_note)

        midi = root + total_octave * 12 + semitones
        return max(0, min(127, midi))

    def _roll_to_octave(self, roll: float) -> int:
        """
        Map roll angle to octave shift.
          roll > +OCTAVE_TILT_THRESHOLD → +1 octave (or +2 for steeper)
          roll < -OCTAVE_TILT_THRESHOLD → -1 octave (or -2 for steeper)
          level → 0

        This lets the user shift octaves by tilting the hand.
        """
        thresh = config.OCTAVE_TILT_THRESHOLD_DEG
        double_thresh = config.OCTAVE_TILT_THRESHOLD_DEG * 2.0

        if roll > double_thresh:
            return 2
        elif roll > thresh:
            return 1
        elif roll < -double_thresh:
            return -2
        elif roll < -thresh:
            return -1
        else:
            return 0

    def _pitch_to_bend(self, pitch: float) -> int:
        """
        Map pitch angle to MIDI pitch bend value.

        MIDI pitch bend is a 14-bit signed value: -8192 to +8191.
        0 = no bend. We map pitch angle linearly:
          pitch = 0  → bend = 0 (no bend)
          pitch = +45 → bend = +8191 (bend up by max semitones)
          pitch = -45 → bend = -8192 (bend down)

        The actual bend range in semitones is set on the synthesizer
        (typically ±2 semitones). This just sends the control value.
        """
        max_bend = 8191
        max_pitch = config.PITCH_BEND_RANGE_DEG  # e.g. 45 degrees
        ratio = max(-1.0, min(1.0, pitch / max_pitch))
        return int(ratio * max_bend)

    def _pressure_to_velocity(self, pressure_pct: float) -> int:
        """
        Map pressure percentage to MIDI velocity (1-127).

        MIDI velocity 0 is reserved for note-off. Minimum playable velocity
        is 1. We map 0% pressure to a minimum velocity and 100% pressure to 127.
        The minimum ensures notes are always audible when triggered.
        """
        min_vel = config.MIN_VELOCITY
        max_vel = 127
        vel = min_vel + pressure_pct * (max_vel - min_vel)
        return max(1, min(127, int(vel)))

    def _gesture_to_mode(self, gesture_id: int, gesture_name: str) -> str:
        """
        Map detected gesture to a performance mode.

        CLOSED_FIST no longer mutes: bending all fingers plays all notes.
        OPEN_HAND  → PLAY (normal performance)
        SHAKE      → TREMOLO (rapid note repetition effect)
        Other      → keep current mode
        """
        if gesture_id == 11:  # SHAKE
            return "TREMOLO"
        elif gesture_id == 0:  # OPEN_HAND
            return "PLAY"
        else:
            # Keep current mode for other gestures
            return self._mode

    # -------------------------------------------------------------------------
    # Diagnostics
    # -------------------------------------------------------------------------

    def print_summary(self):
        print(f"[Mapping] Scale: {self._scale_name} ({self._scale_pattern})")
        print(f"[Mapping] Root: MIDI {self._root_note} ({self._note_name(self._root_note)})")
        print(f"[Mapping] Base octave: {self._base_octave}")
        print(f"[Mapping] Finger degrees: {self._finger_degrees}")
        notes = [self._midi_note_for_finger(i, 0) for i in range(4)]
        names = [self._note_name(n) for n in notes]
        print(f"[Mapping] Base octave notes: {notes} = {names}")

    @staticmethod
    def _note_name(midi_note: int) -> str:
        """Convert a MIDI note number to a human-readable name like 'C4'."""
        names = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
        octave = midi_note // 12 - 1
        name = names[midi_note % 12]
        return f"{name}{octave}"
