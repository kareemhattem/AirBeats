# =============================================================================
# AirBeats — Acquisition pipeline
# pipeline.py
#
# The acquisition thread: read packet -> calibrate + filter -> fuse ->
# gestures -> musical mapping (with the KNN note gate) -> sound -> log ->
# queue for the GUI. Shared by main.py (terminal + matplotlib) and app.py
# (Qt desktop app). The packet source can be a SerialReader or a
# storage.replay.ReplaySource (same interface).
# =============================================================================

import queue
import threading
import time

import config
from acquisition.serial_reader import SerialReader
from storage.data_logger import DataLogger
from processing.calibration import Calibration
from processing.filters import SignalProcessor
from sensor_fusion.fusion import SensorFusion
from gesture_recognition.gestures import GestureRecognizer
from music.mapping import MusicalMapping
from music.midi_engine import MidiEngine


# =============================================================================
# Acquisition thread
# =============================================================================

class AcquisitionThread(threading.Thread):
    """
    Reads, processes, fuses, recognises, logs, and enqueues packets.
    No matplotlib or Tk calls ever happen in this thread.
    """

    def __init__(self, reader: SerialReader, logger: DataLogger,
                 processor: SignalProcessor,
                 fusion: SensorFusion,
                 recognizer: GestureRecognizer,
                 mapping: MusicalMapping,
                 midi_engine: MidiEngine,
                 packet_queue: queue.Queue, stop_event: threading.Event,
                 calibration: Calibration = None):
        super().__init__(daemon=True, name="AcquisitionThread")
        self._reader     = reader
        self._logger     = logger
        self._processor  = processor
        self._fusion     = fusion
        self._recognizer = recognizer
        self._mapping    = mapping
        self._midi       = midi_engine
        self._queue      = packet_queue
        self._stop_event       = stop_event
        self._cal        = calibration

        # Packets since the last (re)connect; the wiring check runs once
        # WIRING_CHECK_PACKET packets in, when readings have settled.
        self._packets_since_connect = 0
        self.packets_total   = 0
        self.packets_dropped = 0
        self._t_start        = None

        # Latest processed packet — stored for the GUI thread's diagnostic
        # command. The GUI thread only reads this dict during a 'd' command;
        # it never writes to it. Python's GIL makes dict reference assignment
        # atomic, so no lock is needed for this read-only diagnostic access.
        self.last_processed = None

        # While calibration is sampling, this is a list and every raw flex
        # reading is appended to it, so calibration sees every packet.
        self.calib_sink = None

        self._floating_prev = None

        # Set by CalibrationSession: while True no notes are played.
        self.notes_muted = False
        self._was_muted  = False

    def run(self):
        self._t_start = time.perf_counter()

        while not self._stop_event.is_set():
            if not self._reader.is_connected:
                self._reconnect()
                continue

            raw = self._reader.read_packet()
            if raw is None:
                continue

            self._packets_since_connect += 1
            if (self._cal is not None
                    and self._packets_since_connect == WIRING_CHECK_PACKET):
                print_wiring_check(self._cal, raw)

            sink = self.calib_sink
            if sink is not None:
                sink.append(list(raw["flex"]))

            # Phase 2: calibration + filtering
            processed = self._processor.process(raw)

            floating = processed.get("sensor_floating")
            if floating != self._floating_prev:
                self._floating_prev = floating
                bad = [n for n, f in zip(["Pressure", "Flex1", "Flex2", "Flex3", "Flex4"],
                                         floating or []) if f]
                if bad:
                    print(f"[Sensors] Nothing connected on {', '.join(bad)}: "
                          + ("muted (reads 0 %)." if config.FLOATING_GUARD
                             else "guard is OFF, it may play notes."))
                else:
                    print("[Sensors] All analog channels connected.")

            # Phase 3: sensor fusion (orientation + motion features)
            fusion_data = self._fusion.update(processed)
            processed.update(fusion_data)

            # Phase 3: gesture recognition
            gesture = self._recognizer.update(processed)
            processed["gesture_id"]        = gesture["id"]
            processed["gesture_name"]      = gesture["name"]
            processed["gesture_confidence"]= gesture["confidence"]
            processed["gesture_candidate"] = gesture.get("candidate", "")

            # Phase 4: musical mapping
            musical_state = self._mapping.update(processed)
            processed["musical_state"] = musical_state

            # Phase 5: sound generation
            muted = self.notes_muted
            if self._midi is not None:
                if muted:
                    if not self._was_muted:
                        self._midi.all_notes_off()
                else:
                    if self._was_muted:
                        # Leaving calibration: forget finger states so the
                        # new calibration decides from scratch.
                        self._mapping.reset()
                    else:
                        self._midi.update(musical_state)
            self._was_muted = muted

            self.packets_total += 1

            # Store for diagnostics (read-only from GUI thread)
            self.last_processed = processed

            # Log to CSV
            self._logger.log(processed)

            # Send to dashboard
            try:
                self._queue.put_nowait(processed)
            except queue.Full:
                self.packets_dropped += 1

    def _reconnect(self):
        if not isinstance(self._reader, SerialReader):
            # Replay source closed: nothing to reconnect to.
            self._stop_event.wait(0.1)
            return
        """
        The serial link dropped (cable pulled, or the board reset after a
        short on 5V). Before this, the loop spun at 100% CPU forever with no
        data. Now: silence held notes, then retry every RECONNECT_DELAY_S.
        """
        if self._midi is not None:
            self._midi.all_notes_off()
        self._mapping.reset()
        print(f"[Main] Glove disconnected. Retrying every "
              f"{RECONNECT_DELAY_S:.0f} s...")
        while not self._stop_event.is_set():
            if self._reader.connect():
                print("[Main] Glove reconnected.")
                self._mapping.restart_guard()
                self._packets_since_connect = 0
                return
            self._stop_event.wait(RECONNECT_DELAY_S)

    @property
    def measured_rate_hz(self) -> float:
        if self._t_start is None or self.packets_total == 0:
            return 0.0
        elapsed = time.perf_counter() - self._t_start
        return self.packets_total / elapsed if elapsed > 0 else 0.0


# Wiring check runs on this packet after each connect (0.5 s at 50 Hz).
WIRING_CHECK_PACKET = 25
RECONNECT_DELAY_S   = 2.0


def print_wiring_check(cal: Calibration, raw: dict):
    """Print what looks wrong with the wiring/calibration, or that it is OK."""
    warnings = cal.wiring_warnings(raw)
    if not warnings:
        print(f"[Wiring] OK: flex={raw['flex']} pressure={raw['pressure']}")
        return
    print()
    print("[Wiring] CHECK THE GLOVE (readings with the hand at rest):")
    for w in warnings:
        print(f"  ! {w}")
    print()
