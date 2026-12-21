# =============================================================================
# AirBeats — Central Configuration
# =============================================================================
# All tuneable parameters live here.
# To change the serial port: edit SERIAL_PORT below. That is the ONLY place
# the port is defined. Every other module imports it from here.
# =============================================================================

# -----------------------------------------------------------------------------
# Serial / Arduino
# -----------------------------------------------------------------------------
SERIAL_PORT      = "COM7"     # <-- Change only this if the port changes (Mega shows as COM3 on this PC)
SERIAL_BAUD      = 115200
SERIAL_TIMEOUT_S = 0.1         # Seconds before a read() call gives up.
                               # At 50 Hz (20 ms/sample), 0.1 s = 5 sample
                               # periods. Long enough to catch a real timeout;
                               # short enough not to stall the acquisition loop.
                               # The original 2.0 s would block for 2 seconds
                               # on every missed packet, which is unacceptable.

# -----------------------------------------------------------------------------
# Sampling
# -----------------------------------------------------------------------------
SAMPLE_RATE_HZ      = 50       # Must match SAMPLE_INTERVAL_MS on the Arduino
SAMPLE_INTERVAL_MS  = 20       # 1000 / SAMPLE_RATE_HZ

# -----------------------------------------------------------------------------
# Analog sensor channels
# -----------------------------------------------------------------------------
# ADC is 10-bit on the Arduino Mega: values span 0-1023.
ADC_RESOLUTION_BITS = 10
ADC_MIN             = 0
ADC_MAX             = 1023

# Human-readable channel names, in the same order they appear in the packet
ANALOG_CHANNEL_NAMES = ["Pressure", "Flex1", "Flex2", "Flex3", "Flex4"]
NUM_ANALOG_CHANNELS  = len(ANALOG_CHANNEL_NAMES)

# -----------------------------------------------------------------------------
# IMU channels
# -----------------------------------------------------------------------------
# Accelerometer: g (gravitational units, ~9.81 m/s^2 per unit)
# Gyroscope    : degrees per second
# Set to True when the MPU-6050 is wired up. While False the wiring check
# does not warn about the IMU reading all zeros (the firmware sends 0s when
# no IMU answers). Hand tilt, pitch bend and the 'g' / 'z' commands do
# nothing without it; the fingers and pressure pad work normally.
IMU_CONNECTED = True

IMU_CHANNEL_NAMES = ["AccelX", "AccelY", "AccelZ", "GyroX", "GyroY", "GyroZ"]
NUM_IMU_CHANNELS  = len(IMU_CHANNEL_NAMES)

ACCEL_UNIT = "g"
GYRO_UNIT  = "deg/s"

# -----------------------------------------------------------------------------
# Full channel list (used for CSV headers and dashboards)
# -----------------------------------------------------------------------------
ALL_CHANNEL_NAMES = (
    ["timestamp_ms"]
    + ANALOG_CHANNEL_NAMES
    + IMU_CHANNEL_NAMES
)

# -----------------------------------------------------------------------------
# Data logging
# -----------------------------------------------------------------------------
import os
import sys

# Folder for everything the app writes (recordings, calibration, KNN training,
# profiles, reports). Normally the project folder; in the packaged AirBeats.exe
# it is the folder the exe sits in (the exe's own files live in a temporary
# folder that is deleted when it closes).
BASE_DIR = (os.path.dirname(sys.executable) if getattr(sys, "frozen", False)
            else os.path.dirname(os.path.abspath(__file__)))

# Recordings are saved inside the project folder so they travel with the project
RECORDING_DIR = os.path.join(BASE_DIR, "recordings")

# CSV filename prefix — a timestamp is appended automatically
RECORDING_PREFIX = "airbeats_raw"

# -----------------------------------------------------------------------------
# Phase 2 — Calibration
# -----------------------------------------------------------------------------
import os as _os

# Path to the saved calibration JSON file.
# If the file does not exist the system uses the built-in defaults.
CALIBRATION_FILE = _os.path.join(BASE_DIR, "calibration.json")

# Number of stationary samples to collect for IMU bias calibration.
# At 50 Hz: 150 samples = 3 seconds of still hand.
IMU_CALIBRATION_SAMPLES = 150

# -----------------------------------------------------------------------------
# Phase 2 — Signal Processing
# -----------------------------------------------------------------------------

# Default filter to apply at startup.
# Options: "none", "ema", "moving_average", "butterworth", "median"
DEFAULT_FILTER = "ema"

# EMA alpha: 0.3 gives moderate smoothing. Try 0.1–0.5.
EMA_ALPHA = 0.3

# Moving average window (samples). 5 = 100 ms at 50 Hz.
MA_WINDOW = 5

# Butterworth cutoff (Hz). Human finger gestures are well below 10 Hz.
BUTTERWORTH_CUTOFF_HZ = 10.0
BUTTERWORTH_ORDER     = 2

# Median window (samples, forced odd). 5 = 100 ms at 50 Hz.
MEDIAN_WINDOW = 5

# -----------------------------------------------------------------------------
# Phase 3 — Sensor Fusion
# -----------------------------------------------------------------------------
# Complementary filter coefficient (0-1).
# 0.98 = trust gyro 98%, accel 2%. Higher = smoother but slower drift correction.
COMPLEMENTARY_ALPHA = 0.98

# Accelerometer confidence threshold (g).
# If |accel_magnitude - 1.0| > this, the accelerometer is considered unreliable
# (hand is moving fast, linear acceleration contaminates gravity measurement).
ACCEL_CONFIDENCE_THRESHOLD_G = 0.3

# Motion detection threshold (deg/s).
# Gyro magnitude below this = hand is considered still.
MOTION_THRESHOLD_DEG_S = 15.0

# -----------------------------------------------------------------------------
# Phase 3 — Gesture Recognition
# -----------------------------------------------------------------------------
# Flex percentage thresholds (0.0-1.0).
# Below OPEN_THRESHOLD = finger extended, above CLOSE_THRESHOLD = finger bent.
GESTURE_OPEN_THRESHOLD  = 0.3
GESTURE_CLOSE_THRESHOLD = 0.7

# A flex reading this close to 0 or 1023 means the sensor is disconnected
# (loose wire) or shorted: a working divider never reaches the rails.
# Such readings count as 0% bend instead of 100%.
FLEX_RAIL_MARGIN_ADC = 5

# Dead band (ADC counts) around the calibrated straight value. A reading
# within this many counts of straight is 0% bend; beyond it the bend scales
# from 0% to 100% at the bent value. With flex sensors that move only ~8-10
# counts, ±2 counts of noise would otherwise read as 25-35% bent and start
# notes on a straight finger. Set to 0 to turn off.
FLEX_DEADBAND_ADC = 3

# A reading further past the calibrated bent value than
# max(range, FLEX_GLITCH_MARGIN_ADC) counts cannot come from bending: it is a
# loose contact pulling the pin toward 0 (the 16-read average and the
# capacitor turn a dropout into an in-between value like 150, not 0). Such a
# reading counts as 0% instead of 100%, so it cannot start a note.
FLEX_GLITCH_MARGIN_ADC = 20

# Hand tilt threshold (degrees from level).
GESTURE_TILT_THRESHOLD  = 30.0

# Pressure threshold (0.0-1.0) for PRESS gesture.
GESTURE_PRESS_THRESHOLD = 0.5

# Shake threshold (deg/s). Sustained gyro magnitude above this = SHAKE gesture.
SHAKE_THRESHOLD_DEG_S   = 100.0

# Debounce time (ms). A gesture must be held this long before it is reported.
# Prevents flicker during transitions. At 50 Hz, 200 ms = 10 samples.
GESTURE_DEBOUNCE_MS     = 200

# -----------------------------------------------------------------------------
# Phase 4 — Musical Mapping
# -----------------------------------------------------------------------------
# Default scale: A minor, the key of Fur Elise.
# Fur Elise keys (own root note): a_minor, c_major, f_major, d_minor
# Other scales (built on ROOT_NOTE_MIDI): pentatonic_minor, pentatonic_major,
#   major, natural_minor, blues
DEFAULT_SCALE = "a_minor"

# Root note (MIDI note number). 60 = middle C.
ROOT_NOTE_MIDI = 60

# Base octave (0-8). This shifts all notes up or down by whole octaves.
# 0 = the octave containing the root note as written above.
# The actual octave depends on the root note. For root=60 (C4):
#   octave 0 → C4,  octave 1 → C5,  octave -1 → C3
BASE_OCTAVE = 0

# Finger-to-scale-degree mapping (tilt-to-scale mode).
# Maps flex sensor index (0-3) to a scale degree (position in the scale).
# Degree 0 = root, degree 1 = second note, etc. Ordered like the Fur Elise
# notes (Flex1 highest, Flex4 on the root): 5th, 4th, 2nd, root.
#   A minor  → E5  D5  B4  A4   (the theme: E D# E D# E B D C A)
#   C major  → G5  F5  D5  C5
#   F major  → C5  Bb4 G4  F4
#   D minor  → A4  G4  E4  D4
FINGER_SCALE_DEGREES = [4, 3, 1, 0]

# Note trigger window (bend fraction 0.0-1.0 of the calibrated range).
# A note starts when the bend reaches NOTE_ON_THRESHOLD and stops when the
# finger straightens back below NOTE_OFF_THRESHOLD. Flex sensors only move
# ~30-40 ADC counts, so a low ON point lets a partial bend count.
NOTE_ON_THRESHOLD  = 0.35
NOTE_OFF_THRESHOLD = 0.15

# A finger must be past a threshold for this many packets in a row
# (2 packets = 40 ms at 50 Hz) before its note starts or stops. This stops
# single noisy readings from starting a note or flickering one on and off.
NOTE_DEBOUNCE_PACKETS = 2

# No note can start during this many seconds after connecting, while the
# readings and the IMU reference settle. A finger already bent then plays.
STARTUP_NOTE_GUARD_S = 1.0

# Fixed piano note per finger (MIDI numbers), for Fur Elise:
#   Flex1 = E5 (76), Flex2 = D#5 (75), Flex3 = B4 (71), Flex4 = A4 (69)
# Set to None to use the scale (FINGER_SCALE_DEGREES) instead.
FINGER_NOTES_MIDI = [76, 75, 71, 69]

# Tilt-to-scale mode (toggle with 'g' while running). When ON, the fingers
# play scale degrees and the hand's roll picks the key, from the keys Fur
# Elise moves through. Each zone is TILT_SCALE_ZONE_DEG wide; the zone at
# index len // 2 (A minor) is the level hand:
#   roll < -45 → D minor | -45..-15 → F major | -15..+15 → A minor | > +15 → C major
TILT_SCALES = ["d_minor", "f_major", "a_minor", "c_major"]
TILT_SCALE_ZONE_DEG       = 30.0
TILT_SCALE_HYSTERESIS_DEG = 5.0   # extra tilt needed to leave a zone

# Octave tilt threshold (degrees of roll for one octave shift).
# Roll beyond this → +1 or -1 octave. Beyond 2x this → +2 or -2.
# NOTE: tilt-to-octave is currently turned off in music/mapping.py
# (search for "Tilt-to-octave"). This value is unused until it is back on.
OCTAVE_TILT_THRESHOLD_DEG = 30.0

# Pitch bend range (degrees of pitch for full bend).
# At this angle the pitch bend is at maximum (±8191 in MIDI).
PITCH_BEND_RANGE_DEG = 45.0

# Minimum MIDI velocity (1-127). Notes always play at least this loud.
MIN_VELOCITY = 20

# -----------------------------------------------------------------------------
# Phase 5 — Sound Generation
# -----------------------------------------------------------------------------
# Default instrument preset.
# Options: piano, pad, pluck, bass, bell
DEFAULT_INSTRUMENT = "piano"

# Audio sample rate (Hz). 44100 is CD quality.
AUDIO_SAMPLE_RATE = 44100

# Audio block size (samples). Smaller = lower latency but more CPU.
# 256 samples at 44100 Hz = 5.8 ms latency.
AUDIO_BLOCK_SIZE = 256

# Use the Windows WASAPI audio path when available. It runs at the speakers'
# own sample rate (usually 48000 Hz) and adds ~22 ms of output delay, versus
# ~200 ms for the default MME path. Falls back to the default device if it
# cannot be opened.
AUDIO_PREFER_WASAPI = True

# Output buffer size requested from the sound card: "low", "high" or seconds.
# "high" (the sounddevice default) added ~200 ms between a bend and the sound.
AUDIO_LATENCY = "low"

# Master output volume (0.0 to 1.0).
DEFAULT_VOLUME = 0.5

# Pitch bend range in semitones (±). Standard is 2.
PITCH_BEND_SEMITONES = 2

# -----------------------------------------------------------------------------
# Dashboard layout
# -----------------------------------------------------------------------------
DASHBOARD_UPDATE_INTERVAL_MS = 50    # Redraw every 50 ms (20 Hz visual refresh)
DASHBOARD_HISTORY_SECONDS    = 10    # How many seconds of history to show
DASHBOARD_HISTORY_SAMPLES    = SAMPLE_RATE_HZ * DASHBOARD_HISTORY_SECONDS

# Analog graph y-axis range (raw ADC values)
DASHBOARD_ANALOG_YMIN = 0
DASHBOARD_ANALOG_YMAX = 1023

# IMU graph y-axis ranges
DASHBOARD_ACCEL_YMIN = -4.0    # g
DASHBOARD_ACCEL_YMAX =  4.0
DASHBOARD_GYRO_YMIN  = -300.0  # deg/s
DASHBOARD_GYRO_YMAX  =  300.0

# -----------------------------------------------------------------------------
# DAQ link (protocol, rate, packet integrity)
# -----------------------------------------------------------------------------
# "csv" = text lines (easy to read in the Serial Monitor)
# "binary" = 30-byte frames, about 3x smaller (needed above ~100 Hz at 115200)
SERIAL_PROTOCOL = "csv"
SAMPLE_RATE_CHOICES = [25, 50, 100, 200]

# Window (seconds) used for the live packet-loss %, jitter and rate readouts.
LINK_STATS_WINDOW_S = 2.0

# -----------------------------------------------------------------------------
# Physical units (voltage dividers, see docs/WIRING.md)
# -----------------------------------------------------------------------------
# Sensor between VCC and the pin, fixed resistor from the pin to GND:
#   V = ADC * VCC / 1023          R_sensor = R_fixed * (VCC - V) / V
ADC_VREF_V          = 5.0
FLEX_R_FIXED_OHM    = 34_000.0
PRESSURE_R_FIXED_OHM = 10_000.0

# -----------------------------------------------------------------------------
# KNN note gate
# -----------------------------------------------------------------------------
# A k-nearest-neighbours classifier, trained on your own hand poses, decides
# whether a bent finger is a real "play" or just a neighbour finger dragged
# along / a relaxed hand. A note starts only when the threshold says ON AND
# the KNN agrees with at least KNN_PLAY_PROBABILITY.
KNN_ENABLED          = True
KNN_K                = 7
KNN_PLAY_PROBABILITY = 0.6
KNN_TRAINING_FILE    = os.path.join(BASE_DIR, "knn_training.npz")

# -----------------------------------------------------------------------------
# Phone view (desktop app only)
# -----------------------------------------------------------------------------
# The desktop app serves a mobile web page on the local network. Open
# http://<this PC's IP>:WEB_PORT on a phone connected to the same Wi-Fi (the
# GUI's "Phone" tab shows the address and a QR code). If the port is taken,
# the next few ports are tried.
WEB_ENABLED       = True
WEB_PORT          = 8765
WEB_ALLOW_CONTROL = True       # False = the phone can only watch
WEB_UPDATE_HZ     = 15         # live updates sent to each phone per second

# -----------------------------------------------------------------------------
# Settings profiles (written by the GUI Settings window)
# -----------------------------------------------------------------------------
PROFILE_DIR = os.path.join(BASE_DIR, "profiles")
SETTINGS_KEYS = [
    "SERIAL_PORT", "SAMPLE_RATE_HZ", "SERIAL_PROTOCOL",
    "EMA_ALPHA", "MA_WINDOW", "BUTTERWORTH_CUTOFF_HZ", "MEDIAN_WINDOW",
    "NOTE_ON_THRESHOLD", "NOTE_OFF_THRESHOLD", "NOTE_DEBOUNCE_PACKETS",
    "GESTURE_OPEN_THRESHOLD", "GESTURE_CLOSE_THRESHOLD", "GESTURE_DEBOUNCE_MS",
    "FLEX_DEADBAND_ADC", "MIN_VELOCITY", "DEFAULT_VOLUME", "PITCH_BEND_RANGE_DEG",
    "KNN_ENABLED", "KNN_K", "KNN_PLAY_PROBABILITY",
    "FLEX_R_FIXED_OHM", "PRESSURE_R_FIXED_OHM",
    "FLOATING_GUARD", "FLOATING_NOISE_ADC",
]


def _load_active_profile():
    """Override the values above with the active GUI profile, if any."""
    import json
    marker = os.path.join(PROFILE_DIR, "_active.txt")
    try:
        with open(marker, encoding="utf-8") as f:
            name = f.read().strip()
        with open(os.path.join(PROFILE_DIR, name + ".json"), encoding="utf-8") as f:
            values = json.load(f)
    except (OSError, ValueError):
        return None
    g = globals()
    for k, v in values.items():
        if k in SETTINGS_KEYS:
            g[k] = v
    g["SAMPLE_INTERVAL_MS"] = 1000 / g["SAMPLE_RATE_HZ"]
    return name


ACTIVE_PROFILE = _load_active_profile()

# -----------------------------------------------------------------------------
# Disconnected-sensor guard (processing/sensor_health.py)
# -----------------------------------------------------------------------------
# A channel with nothing connected "floats" and looks like movement. When the
# guard is on, such a channel reads 0 % so it cannot play notes.
FLOATING_GUARD     = True
# Robust sample-to-sample noise (ADC counts, median based) above which a
# channel counts as disconnected. Wired sensors measured 0.6-13 (worst: a
# loose contact). Only a fallback: the firmware's pull-up probe is the main check.
FLOATING_NOISE_ADC = 20.0
