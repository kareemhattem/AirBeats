# =============================================================================
# AirBeats — Recording replay and export
# storage/replay.py
#
# ReplaySource : plays a recorded CSV back through the live pipeline. It has
#                the same interface as SerialReader (connect, read_packet,
#                is_connected, stats, ...), so the AcquisitionThread cannot
#                tell a replay from the real glove. Play / pause / seek and
#                0.5x / 1x / 2x speed.
# load_raw     : read the raw sensor columns of a recording.
# render_notes : run a recording through calibration -> filters -> fusion ->
#                gestures -> mapping offline and collect note on/off events.
# export_*     : CSV copy, HDF5, MIDI file, WAV audio.
# =============================================================================

import csv
import shutil
import struct
import threading
import time
import wave

import numpy as np

import config
from acquisition.link_stats import LinkStats

_RAW = ["Pressure", "Flex1", "Flex2", "Flex3", "Flex4",
        "AccelX", "AccelY", "AccelZ", "GyroX", "GyroY", "GyroZ"]


def load_raw(path: str) -> list:
    """List of raw packet dicts (same keys as SerialReader packets)."""
    packets = []
    with open(path, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            try:
                t_us = (int(float(row["timestamp_us"])) if row.get("timestamp_us")
                        else int(float(row["timestamp_ms"])) * 1000)
                seq = int(row["seq"]) if row.get("seq") else None
                v = [float(row[c]) for c in _RAW]
            except (KeyError, ValueError):
                continue
            packets.append({
                "seq": seq, "timestamp_us": t_us, "timestamp_ms": t_us // 1000,
                "pressure": int(v[0]), "flex": [int(x) for x in v[1:5]],
                "accelerometer": v[5:8], "gyroscope": v[8:11],
                "fw_floating": None,
            })
    return packets


class ReplaySource:
    """Drop-in replacement for SerialReader that reads a recording."""

    def __init__(self, path: str):
        self.path = path
        self.packets = load_raw(path)
        self.stats = LinkStats(config.LINK_STATS_WINDOW_S)
        self.port = "replay"
        self.protocol = "replay"
        self.rate_hz = config.SAMPLE_RATE_HZ
        self.bytes_received = 0
        self.legacy_firmware = False
        self._lock = threading.Lock()
        self._open = False
        self._index = 0
        self._speed = 1.0
        self._paused = False
        self._anchor()

    # --- SerialReader interface ----------------------------------------------
    def connect(self) -> bool:
        self._open = bool(self.packets)
        return self._open

    def disconnect(self):
        self._open = False

    @property
    def is_connected(self) -> bool:
        return self._open

    @property
    def packets_malformed(self) -> int:
        return 0

    def send_command(self, cmd: str) -> bool:
        return False

    def set_rate(self, hz):
        pass

    def set_protocol(self, protocol):
        pass

    def read_packet(self):
        with self._lock:
            if self._paused or self._index >= len(self.packets):
                wait = 0.02
            else:
                p = self.packets[self._index]
                due = self._wall0 + (p["timestamp_us"] - self._t0) / 1e6 / self._speed
                wait = due - time.perf_counter()
                if wait <= 0:
                    self._index += 1
                    packet = dict(p, host_time=time.perf_counter())
                    self.stats.on_packet(p["seq"], p["timestamp_us"])
                    return packet
        time.sleep(min(max(wait, 0.0), 0.02))
        return None

    # --- transport controls --------------------------------------------------
    def _anchor(self):
        self._wall0 = time.perf_counter()
        i = min(self._index, len(self.packets) - 1)
        self._t0 = self.packets[i]["timestamp_us"] if self.packets else 0

    @property
    def position(self) -> int:
        return self._index

    @property
    def length(self) -> int:
        return len(self.packets)

    @property
    def duration_s(self) -> float:
        if len(self.packets) < 2:
            return 0.0
        return (self.packets[-1]["timestamp_us"] - self.packets[0]["timestamp_us"]) / 1e6

    @property
    def paused(self) -> bool:
        return self._paused

    @property
    def finished(self) -> bool:
        return self._index >= len(self.packets)

    def set_paused(self, paused: bool):
        with self._lock:
            self._paused = paused
            self._anchor()

    def set_speed(self, speed: float):
        with self._lock:
            self._speed = float(speed)
            self._anchor()

    def seek(self, index: int):
        with self._lock:
            self._index = max(0, min(int(index), len(self.packets)))
            self.stats.reset()
            self._anchor()


# =============================================================================
# Offline rendering + export
# =============================================================================

def render_notes(path: str, calibration=None, note_gate=None) -> tuple:
    """
    Run a recording through the same pipeline as the live app and return
    (events, duration_s); events = [(t_s, "on"|"off", midi_note, velocity)].
    """
    from processing.calibration import Calibration
    from processing.filters import SignalProcessor, EMAFilter
    from sensor_fusion.fusion import SensorFusion
    from gesture_recognition.gestures import GestureRecognizer
    from music.mapping import MusicalMapping

    packets = load_raw(path)
    if not packets:
        return [], 0.0
    cal = calibration
    if cal is None:
        cal = Calibration()
        cal.load(config.CALIBRATION_FILE)
    proc = SignalProcessor(cal)
    proc.set_filter(EMAFilter, alpha=config.EMA_ALPHA)
    fusion = SensorFusion()
    rec = GestureRecognizer()
    mapping = MusicalMapping()
    mapping.note_gate = note_gate

    t0 = packets[0]["timestamp_us"]
    events = []
    for raw in packets:
        p = proc.process(raw)
        p.update(fusion.update(p))
        g = rec.update(p)
        p["gesture_id"], p["gesture_name"] = g["id"], g["name"]
        ms = mapping.update(p)
        t = (raw["timestamp_us"] - t0) / 1e6
        for n in ms["released_notes"]:
            if n["midi_note"] is not None:
                events.append((t, "off", n["midi_note"], 0))
        for n in ms["active_notes"]:
            events.append((t, "on", n["midi_note"], n["velocity"]))
    duration = (packets[-1]["timestamp_us"] - t0) / 1e6
    return events, duration


def export_csv(src: str, dst: str):
    shutil.copyfile(src, dst)


def export_hdf5(src: str, dst: str):
    try:
        import h5py
    except ImportError:
        raise RuntimeError("HDF5 export needs h5py:  pip install h5py")
    with open(src, newline="", encoding="utf-8") as f:
        rows = list(csv.reader(f))
    header, data = rows[0], rows[1:]
    with h5py.File(dst, "w") as h:
        for j, name in enumerate(header):
            col = [r[j] if j < len(r) else "" for r in data]
            try:
                h.create_dataset(name, data=np.array(
                    [float(c) if c != "" else np.nan for c in col]))
            except ValueError:
                h.create_dataset(name, data=np.array(col, dtype="S"))


def _varlen(n: int) -> bytes:
    out = [n & 0x7F]
    n >>= 7
    while n:
        out.insert(0, (n & 0x7F) | 0x80)
        n >>= 7
    return bytes(out)


def export_midi(src: str, dst: str, events=None):
    """Standard MIDI file, type 0, 120 bpm, 480 ticks per beat."""
    if events is None:
        events, _ = render_notes(src)
    ticks_per_s = 960                        # 480 ticks/beat * 2 beats/s
    track = bytearray(b"\x00\xFF\x51\x03\x07\xA1\x20")   # tempo 500000 us/beat
    last = 0
    for t, kind, note, vel in sorted(events, key=lambda e: (e[0], e[1] == "on")):
        tick = int(round(t * ticks_per_s))
        track += _varlen(tick - last)
        last = tick
        track += bytes([0x90 if kind == "on" else 0x80, note & 0x7F,
                        (vel if kind == "on" else 0) & 0x7F])
    track += b"\x00\xFF\x2F\x00"            # end of track
    with open(dst, "wb") as f:
        f.write(b"MThd" + struct.pack(">IHHH", 6, 0, 1, 480))
        f.write(b"MTrk" + struct.pack(">I", len(track)) + track)


def export_wav(src: str, dst: str, instrument: str = None, events=None):
    """Render the recording's notes with the built-in synthesizer."""
    from music.synthesizer import Voice, INSTRUMENT_PRESETS
    if events is None:
        events, duration = render_notes(src)
    else:
        duration = max((e[0] for e in events), default=0.0)
    inst = INSTRUMENT_PRESETS[instrument or config.DEFAULT_INSTRUMENT]
    fs, block = config.AUDIO_SAMPLE_RATE, 256
    total = int((duration + 2.0) * fs)
    out = np.zeros(total, dtype=np.float32)
    voices, pending = {}, sorted(events, key=lambda e: e[0])
    k = 0
    for start in range(0, total, block):
        t = start / fs
        while k < len(pending) and pending[k][0] <= t:
            _, kind, note, vel = pending[k]
            if kind == "on":
                voices[(note, k)] = Voice(note, vel, inst, fs)
            else:
                for key, v in voices.items():
                    if key[0] == note:
                        v.note_off()
            k += 1
        n = min(block, total - start)
        for key in list(voices):
            out[start:start + n] += voices[key].render(n)
            if voices[key].is_done:
                del voices[key]
    out = np.tanh(out * config.DEFAULT_VOLUME)
    with wave.open(dst, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(fs)
        w.writeframes((out * 32767).astype("<i2").tobytes())
