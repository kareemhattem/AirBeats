# =============================================================================
# AirBeats — GUI engine
# gui/engine.py
#
# Owns the processing objects (calibration, filters, fusion, gestures,
# mapping + KNN gate, synth, logger) and one packet source at a time: the
# glove (SerialReader) or a recording (ReplaySource). The Qt window only
# talks to this object; the acquisition itself runs in pipeline.py's thread.
# =============================================================================

import queue
import threading

import config
from acquisition.serial_reader import SerialReader
from gesture_recognition.gestures import GestureRecognizer
from gesture_recognition.note_knn import NoteKNN
from music.mapping import MusicalMapping
from music.midi_engine import MidiEngine
from music.synthesizer import Synthesizer
from pipeline import AcquisitionThread
from processing.calibration import Calibration
from processing.filters import (SignalProcessor, EMAFilter, MovingAverageFilter,
                                ButterworthFilter, MedianFilter)
from sensor_fusion.fusion import SensorFusion
from storage.data_logger import DataLogger
from storage.replay import ReplaySource

FILTERS = {
    "None":           None,
    "EMA":            EMAFilter,
    "Moving average": MovingAverageFilter,
    "Butterworth":    ButterworthFilter,
    "Median":         MedianFilter,
}


class Engine:
    def __init__(self):
        self.cal = Calibration()
        self.cal.load(config.CALIBRATION_FILE)
        self.proc = SignalProcessor(self.cal)
        self.filter_name = {"ema": "EMA", "moving_average": "Moving average",
                            "butterworth": "Butterworth", "median": "Median",
                            "none": "None"}.get(config.DEFAULT_FILTER, "EMA")
        self.filter_params = {
            "alpha": config.EMA_ALPHA, "window": config.MA_WINDOW,
            "cutoff_hz": config.BUTTERWORTH_CUTOFF_HZ,
            "median_window": config.MEDIAN_WINDOW,
        }
        self.rate_hz = int(config.SAMPLE_RATE_HZ)
        self.apply_filter()

        self.fusion = SensorFusion(sample_rate_hz=self.rate_hz,
                                   alpha=config.COMPLEMENTARY_ALPHA,
                                   accel_confidence_threshold=config.ACCEL_CONFIDENCE_THRESHOLD_G)
        self.recognizer = GestureRecognizer()
        self.mapping = MusicalMapping()
        self.knn = NoteKNN()
        self.knn.load()
        self.mapping.note_gate = self.knn

        self.synth = Synthesizer()
        self.synth.start()
        self.synth.set_volume(config.DEFAULT_VOLUME)
        self.midi = MidiEngine(self.synth) if self.synth.is_running else None

        self.logger = DataLogger()
        self.queue = queue.Queue(maxsize=4000)
        self.source = None
        self.thread = None
        self._stop = None
        self._connect_id = 0           # bumped by every connect/disconnect
        self.status = "disconnected"   # disconnected / connecting / live / replay / failed
        self.status_text = ""

    # -------------------------------------------------------------------------
    # Filters
    # -------------------------------------------------------------------------
    def apply_filter(self, name=None, **params):
        if name:
            self.filter_name = name
        self.filter_params.update(params)
        cls = FILTERS[self.filter_name]
        fp = self.filter_params
        if cls is EMAFilter:
            self.proc.set_filter(cls, alpha=fp["alpha"])
        elif cls is MovingAverageFilter:
            self.proc.set_filter(cls, window=int(fp["window"]))
        elif cls is ButterworthFilter:
            cutoff = min(fp["cutoff_hz"], 0.45 * self.rate_hz)
            self.proc.set_filter(cls, cutoff_hz=cutoff, sample_hz=self.rate_hz,
                                 order=config.BUTTERWORTH_ORDER)
        elif cls is MedianFilter:
            self.proc.set_filter(cls, window=int(fp["median_window"]))
        else:
            self.proc.set_filter(None)

    # -------------------------------------------------------------------------
    # Sources
    # -------------------------------------------------------------------------
    def connect_serial(self, port, rate_hz, protocol):
        """Connect in the background (the board takes ~2 s to reset)."""
        self.disconnect()
        self.status, self.status_text = "connecting", f"Connecting to {port}..."
        self.set_rate(rate_hz, send=False)
        my_id = self._connect_id

        def work():
            reader = SerialReader(port, rate_hz=rate_hz, protocol=protocol)
            ok = reader.connect()
            if my_id != self._connect_id:      # Disconnect clicked meanwhile
                reader.disconnect()
                return
            if ok:
                self._start(reader)
                self.status, self.status_text = "live", f"{port} · {rate_hz} Hz · {protocol}"
            else:
                self.status, self.status_text = "failed", f"Could not open {port}"
        threading.Thread(target=work, daemon=True).start()

    def open_replay(self, path):
        self.disconnect()
        src = ReplaySource(path)
        if not src.connect():
            self.status, self.status_text = "failed", "Recording has no data"
            return None
        self._start(src)
        self.status, self.status_text = "replay", path
        return src

    def _start(self, source):
        self.source = source
        self._stop = threading.Event()
        self.mapping.reset()
        self.mapping.restart_guard()
        self.thread = AcquisitionThread(
            source, self.logger, self.proc, self.fusion, self.recognizer,
            self.mapping, self.midi, self.queue, self._stop, calibration=self.cal)
        self.thread.start()

    def disconnect(self):
        self._connect_id += 1
        if self._stop is not None:
            self._stop.set()
        if self.thread is not None:
            self.thread.join(timeout=1.5)
        if self.source is not None:
            self.source.disconnect()
        if self.midi is not None:
            self.midi.all_notes_off()
        self.mapping.reset()
        self.thread = self.source = self._stop = None
        self.status, self.status_text = "disconnected", ""

    @property
    def is_replay(self) -> bool:
        return isinstance(self.source, ReplaySource)

    def set_rate(self, hz, send=True):
        self.rate_hz = int(hz)
        config.SAMPLE_RATE_HZ = self.rate_hz
        config.SAMPLE_INTERVAL_MS = 1000 / self.rate_hz
        self.apply_filter()                         # Butterworth depends on fs
        if send and isinstance(self.source, SerialReader):
            self.source.set_rate(self.rate_hz)

    def set_protocol(self, protocol):
        if isinstance(self.source, SerialReader):
            self.source.set_protocol(protocol)

    def mute(self, muted: bool):
        if self.thread is not None:
            self.thread.notes_muted = muted

    def shutdown(self):
        self.disconnect()
        if self.logger.is_recording:
            self.logger.stop()
        if self.synth.is_running:
            self.synth.stop()
