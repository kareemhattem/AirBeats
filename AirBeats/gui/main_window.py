# =============================================================================
# AirBeats — desktop app main window (PyQt6 + pyqtgraph)
#
# Tabs: Acquisition · Signal processing · Orientation · Music · Recordings ·
#       Analysis.  Left dock: health / status panel.
# A 30 Hz timer drains the packet queue filled by the acquisition thread and
# redraws only the visible tab; a 5 Hz timer refreshes tables and lights.
# =============================================================================

import collections
import json
import math
import os
import queue
import time

import numpy as np
import pyqtgraph as pg
from PyQt6.QtCore import Qt, QTimer, QUrl, QBuffer, QByteArray, QIODevice, QPointF
from PyQt6.QtGui import (QAction, QKeySequence, QPalette, QColor, QDesktopServices, QFont,
                         QImage, QPainter, QPainterPath, QPen, QLinearGradient)
from PyQt6.QtWidgets import (QMainWindow, QWidget, QTabWidget, QToolBar, QComboBox,
                             QPushButton, QLabel, QSlider, QCheckBox, QVBoxLayout,
                             QHBoxLayout, QGridLayout, QGroupBox, QTableWidget,
                             QTableWidgetItem, QDockWidget, QListWidget, QPlainTextEdit,
                             QFileDialog, QMessageBox, QProgressBar, QSplitter,
                             QApplication, QHeaderView)

import config
from acquisition.serial_reader import list_ports
from music.mapping import SCALE_NAMES
from music.synthesizer import INSTRUMENT_NAMES
from processing.units import format_ohms
from storage import replay as rec
from gui.engine import Engine, FILTERS
from gui.phone_server import PhoneServer
from gui.widgets import (HandWidget, PianoWidget, GaugeWidget, CubeWidget,
                         GestureIndicator, StatusLight, QrWidget, note_name,
                         GREEN, YELLOW, RED, GREY)
from gui.dialogs import CalibrationWizard, KnnWizard, SettingsDialog, PerformanceWindow

ANALOG = ["Pressure", "Flex1", "Flex2", "Flex3", "Flex4"]
COLORS = ["#e67e22", "#2ecc71", "#3498db", "#9b59b6", "#e74c3c", "#1abc9c"]
HISTORY_S = 10
MAXLEN = HISTORY_S * 500
NOTES_FILE = os.path.join(config.RECORDING_DIR, "notes.json")


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("AirBeats")
        self.resize(1400, 880)
        self.engine = Engine()
        self.wizard = None
        self.perf = None
        self.last = None
        self.dark = True
        self.plots = []
        self.buf = {k: collections.deque(maxlen=MAXLEN) for k in
                    ["t", "roll", "pitch"] +
                    [f"a{i}" for i in range(5)] + [f"pct{i}" for i in range(5)] +
                    [f"filt{i}" for i in range(5)] + [f"acc{i}" for i in range(3)] +
                    [f"gyr{i}" for i in range(3)]}

        # Phone view: a mobile web page served on this network (Phone tab).
        self.phone = PhoneServer(config.WEB_PORT, config.WEB_UPDATE_HZ,
                                 config.WEB_ALLOW_CONTROL)
        self.phone.meta = {"instruments": INSTRUMENT_NAMES, "scales": SCALE_NAMES}
        self.phone.icon_png = _app_icon_png()
        self._phone_sent = 0.0
        self._phone_urls = []
        self._phone_urls_at = 0.0

        self._build_toolbars()
        self._build_menus()
        self.tabs = QTabWidget()
        self.tabs.addTab(self._tab_acquisition(), "Acquisition")
        self.tabs.addTab(self._tab_signal(), "Signal processing")
        self.tabs.addTab(self._tab_orientation(), "Orientation")
        self.tabs.addTab(self._tab_music(), "Music")
        self.tabs.addTab(self._tab_recordings(), "Recordings")
        self.tabs.addTab(self._tab_analysis(), "Analysis")
        self.tabs.addTab(self._tab_phone(), "Phone")
        self.setCentralWidget(self.tabs)
        self._build_health()
        self.apply_theme(True)
        if config.WEB_ENABLED:
            self._phone_toggle(True)

        self.fast = QTimer(self, timeout=self._tick)
        self.fast.start(33)
        self.slow = QTimer(self, timeout=self._slow_tick)
        self.slow.start(200)

    # =========================================================================
    # Toolbars and menus
    # =========================================================================
    def _build_toolbars(self):
        tb = QToolBar("Connection")
        tb.setMovable(False)
        self.addToolBar(tb)
        self.port = QComboBox()
        self.port.setMinimumWidth(220)
        self._refresh_ports()
        refresh = QPushButton("⟳")
        refresh.setToolTip("Look for serial ports again")
        refresh.clicked.connect(self._refresh_ports)
        self.rate = QComboBox()
        self.rate.addItems([f"{r} Hz" for r in config.SAMPLE_RATE_CHOICES])
        self.rate.setCurrentText(f"{config.SAMPLE_RATE_HZ} Hz")
        self.rate.currentTextChanged.connect(
            lambda t: self.engine.set_rate(int(t.split()[0])))
        self.proto = QComboBox()
        self.proto.addItems(["csv", "binary"])
        self.proto.setCurrentText(config.SERIAL_PROTOCOL)
        self.proto.currentTextChanged.connect(self.engine.set_protocol)
        self.connect_btn = QPushButton("Connect")
        self.connect_btn.clicked.connect(self._toggle_connect)
        self.rec_btn = QPushButton("● Record")
        self.rec_btn.setShortcut(QKeySequence("Ctrl+R"))
        self.rec_btn.clicked.connect(self._toggle_record)
        for w in (QLabel(" Port "), self.port, refresh, QLabel("  Rate "), self.rate,
                  QLabel("  Protocol "), self.proto, self.connect_btn, self.rec_btn):
            tb.addWidget(w)

        self.addToolBarBreak()
        tb2 = QToolBar("Sound")
        tb2.setMovable(False)
        self.addToolBar(tb2)
        self.filter_box = QComboBox()
        self.filter_box.addItems(list(FILTERS))
        self.filter_box.setCurrentText(self.engine.filter_name)
        self.filter_box.currentTextChanged.connect(self._set_filter)
        self.scale_box = QComboBox()
        self.scale_box.addItems(SCALE_NAMES)
        self.scale_box.setCurrentText(self.engine.mapping.scale_name)
        self.scale_box.currentTextChanged.connect(self.engine.mapping.set_scale)
        self.tilt = QCheckBox("tilt picks scale")
        self.tilt.toggled.connect(lambda on: self.engine.mapping.tilt_scales != on
                                  and self.engine.mapping.toggle_tilt_scales())
        self.inst_box = QComboBox()
        self.inst_box.addItems(INSTRUMENT_NAMES)
        self.inst_box.setCurrentText(self.engine.synth.instrument_name)
        self.inst_box.currentTextChanged.connect(self.engine.synth.set_instrument)
        self.volume = QSlider(Qt.Orientation.Horizontal)
        self.volume.setRange(0, 100)
        self.volume.setValue(int(config.DEFAULT_VOLUME * 100))
        self.volume.setFixedWidth(120)
        self.volume.valueChanged.connect(lambda v: self.engine.synth.set_volume(v / 100))
        self.knn_box = QCheckBox("KNN note gate")
        self.knn_box.setChecked(config.KNN_ENABLED)
        self.knn_box.toggled.connect(lambda on: setattr(config, "KNN_ENABLED", on))
        tone = QPushButton("Test tone")
        tone.clicked.connect(self._test_tone)
        for w in (QLabel(" Filter "), self.filter_box, QLabel("  Scale "), self.scale_box,
                  self.tilt, QLabel("  Instrument "), self.inst_box, QLabel("  Volume "),
                  self.volume, self.knn_box, tone):
            tb2.addWidget(w)

    def _build_menus(self):
        m = self.menuBar()
        f = m.addMenu("&File")
        self._act(f, "Replay a recording...", self._open_replay, "Ctrl+O")
        self._act(f, "Analyze recording(s)...", self._analyze_pick)
        f.addSeparator()
        self._act(f, "Quit", self.close, "Ctrl+Q")
        t = m.addMenu("&Tools")
        self._act(t, "Calibration wizard...", self._calibrate)
        self._act(t, "Train KNN note detector...", self._train_knn)
        self._act(t, "Re-zero IMU (hold hand neutral)", self._rezero)
        t.addSeparator()
        self._act(t, "Settings...", self._settings, "Ctrl+,")
        v = m.addMenu("&View")
        self.dark_act = self._act(v, "Dark theme", lambda: self.apply_theme(not self.dark))
        self.dark_act.setCheckable(True)
        self.dark_act.setChecked(True)
        self._act(v, "Performance mode", self._performance, "F11")

    def _act(self, menu, text, fn, key=None):
        a = QAction(text, self)
        a.triggered.connect(fn)
        if key:
            a.setShortcut(QKeySequence(key))
        menu.addAction(a)
        return a

    def _plot(self, title, ylabel, yrange=None):
        p = pg.PlotWidget(title=title)
        p.showGrid(x=True, y=True, alpha=0.25)
        p.setLabel("left", ylabel)
        p.setLabel("bottom", "seconds")
        p.addLegend(offset=(5, 5))
        p.getAxis("left").enableAutoSIPrefix(False)
        if yrange:
            p.setYRange(*yrange)
        p.setXRange(-HISTORY_S, 0)
        self.plots.append(p)
        return p

    # =========================================================================
    # Tabs
    # =========================================================================
    def _tab_acquisition(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        read = QHBoxLayout()
        self.readouts = {}
        for key in ("Sampling rate", "Packet loss", "Corrupted", "Jitter σ",
                    "Throughput", "Format"):
            box = QGroupBox(key)
            lbl = QLabel("—")
            lbl.setFont(QFont("Segoe UI", 16, QFont.Weight.Bold))
            QVBoxLayout(box).addWidget(lbl)
            self.readouts[key] = lbl
            read.addWidget(box)
        lay.addLayout(read)

        split = QSplitter(Qt.Orientation.Vertical)
        pa = self._plot("Analog channels (raw ADC)", "ADC", (0, 1023))
        self.curves_a = [pa.plot(pen=pg.mkPen(COLORS[i], width=1.5), name=ANALOG[i])
                         for i in range(5)]
        pacc = self._plot("Accelerometer", "g")
        self.curves_acc = [pacc.plot(pen=pg.mkPen(COLORS[i], width=1.5), name=n)
                           for i, n in enumerate(["ax", "ay", "az"])]
        pg_ = self._plot("Gyroscope", "deg/s")
        self.curves_gyr = [pg_.plot(pen=pg.mkPen(COLORS[i + 3], width=1.5), name=n)
                           for i, n in enumerate(["gx", "gy", "gz"])]
        for p in (pa, pacc, pg_):
            split.addWidget(p)

        self.quality = QTableWidget(5, 7)
        self.quality.setHorizontalHeaderLabels(
            ["ADC", "Voltage", "Sensor resistance", "Noise σ (ADC)", "SNR", "Range used", "Status"])
        self.quality.setVerticalHeaderLabels(ANALOG)
        self.quality.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.quality.setMinimumHeight(190)
        split.addWidget(self.quality)
        split.setSizes([300, 170, 170, 220])
        lay.addWidget(split, 1)
        return w

    def _tab_signal(self):
        w = QWidget()
        lay = QHBoxLayout(w)
        side = QVBoxLayout()
        self.sig_channel = QComboBox()
        self.sig_channel.addItems(ANALOG)
        self.sig_channel.setCurrentIndex(1)
        side.addWidget(QLabel("Channel"))
        side.addWidget(self.sig_channel)
        side.addWidget(QLabel("Filter"))
        self.filter_box2 = QComboBox()
        self.filter_box2.addItems(list(FILTERS))
        self.filter_box2.setCurrentText(self.engine.filter_name)
        self.filter_box2.currentTextChanged.connect(self.filter_box.setCurrentText)
        side.addWidget(self.filter_box2)

        def slider(label, lo, hi, val, scale, key):
            lbl = QLabel()
            s = QSlider(Qt.Orientation.Horizontal)
            s.setRange(lo, hi)
            s.setValue(int(round(val * scale)))

            def changed(v):
                lbl.setText(f"{label}: {v / scale:g}")
                self.engine.apply_filter(**{key: v / scale})
            s.valueChanged.connect(changed)
            lbl.setText(f"{label}: {val:g}")
            side.addWidget(lbl)
            side.addWidget(s)
            return s

        fp = self.engine.filter_params
        slider("EMA α", 2, 100, fp["alpha"], 100, "alpha")
        slider("Moving average window", 1, 25, fp["window"], 1, "window")
        self.cut_slider = slider("Butterworth cutoff (Hz)", 1, 90, fp["cutoff_hz"], 1, "cutoff_hz")
        slider("Median window", 1, 15, fp["median_window"], 1, "median_window")
        hint = QLabel("Grey = calibrated signal before filtering, colour = after. Move a "
                      "slider and watch the lag / smoothing change live.")
        hint.setWordWrap(True)
        side.addWidget(hint)
        side.addStretch(1)
        lay.addLayout(side)

        right = QSplitter(Qt.Orientation.Vertical)
        po = self._plot("Before / after filtering", "% (bend or pressure)", (-5, 105))
        self.c_raw = po.plot(pen=pg.mkPen("#95a5a6", width=1.5), name="before")
        self.c_filt = po.plot(pen=pg.mkPen("#3498db", width=2.5), name="after")
        self.fft_plot = pg.PlotWidget(title="Live spectrum (last 256 raw samples)")
        self.fft_plot.setLabel("bottom", "frequency (Hz)")
        self.fft_plot.setLabel("left", "magnitude (dB)")
        self.fft_plot.showGrid(x=True, y=True, alpha=0.25)
        self.fft_plot.addItem(pg.InfiniteLine(10, pen=pg.mkPen("#e67e22", style=Qt.PenStyle.DashLine),
                                              label="10 Hz", labelOpts={"position": 0.9}))
        self.plots.append(self.fft_plot)
        self.c_fft = self.fft_plot.plot(pen=pg.mkPen("#2ecc71", width=1.5))
        right.addWidget(po)
        right.addWidget(self.fft_plot)
        lay.addWidget(right, 1)
        return w

    def _tab_orientation(self):
        w = QWidget()
        g = QGridLayout(w)
        self.g_roll = GaugeWidget("Roll", 180)
        self.g_pitch = GaugeWidget("Pitch", 90)
        self.cube = CubeWidget()
        self.orient_info = QLabel("")
        self.orient_info.setFont(QFont("Segoe UI", 12))
        rz = QPushButton("Re-zero IMU (hold the hand in the neutral pose)")
        rz.clicked.connect(self._rezero)
        g.addWidget(self.g_roll, 0, 0)
        g.addWidget(self.g_pitch, 1, 0)
        g.addWidget(self.cube, 0, 1, 2, 1)
        g.addWidget(self.orient_info, 2, 0)
        g.addWidget(rz, 2, 1)
        g.setColumnStretch(1, 2)
        return w

    def _tab_music(self):
        w = QWidget()
        g = QGridLayout(w)
        self.hand = HandWidget()
        self.gesture = GestureIndicator()
        info = QGroupBox("Musical state")
        ig = QGridLayout(info)
        self.m_labels = {}
        for r, k in enumerate(["Mode", "Scale", "Octave shift", "Notes playing"]):
            ig.addWidget(QLabel(k), r, 0)
            self.m_labels[k] = QLabel("—")
            self.m_labels[k].setFont(QFont("Segoe UI", 12, QFont.Weight.Bold))
            ig.addWidget(self.m_labels[k], r, 1)
        self.bend_bar = QProgressBar()
        self.bend_bar.setRange(-8192, 8191)
        self.bend_bar.setFormat("pitch bend %v")
        self.mod_bar = QProgressBar()
        self.mod_bar.setRange(0, 127)
        self.mod_bar.setFormat("modulation %v")
        self.vel_bar = QProgressBar()
        self.vel_bar.setRange(0, 100)
        self.vel_bar.setFormat("pressure %p%")
        for i, b in enumerate((self.bend_bar, self.mod_bar, self.vel_bar)):
            ig.addWidget(b, 4 + i, 0, 1, 2)
        knn = QGroupBox("KNN: P(play) per finger")
        kl = QVBoxLayout(knn)
        self.knn_bars = []
        for i in range(4):
            b = QProgressBar()
            b.setRange(0, 100)
            b.setFormat(f"Finger {i + 1}: %p%")
            kl.addWidget(b)
            self.knn_bars.append(b)
        self.knn_state = QLabel("")
        self.knn_state.setWordWrap(True)
        kl.addWidget(self.knn_state)
        self.piano = PianoWidget(60, 84)
        g.addWidget(self.hand, 0, 0, 3, 1)
        g.addWidget(self.gesture, 0, 1)
        g.addWidget(info, 1, 1)
        g.addWidget(knn, 2, 1)
        g.addWidget(self.piano, 3, 0, 1, 2)
        g.setColumnStretch(0, 3)
        g.setColumnStretch(1, 2)
        return w

    def _tab_recordings(self):
        w = QWidget()
        lay = QHBoxLayout(w)
        left = QVBoxLayout()
        self.rec_list = QListWidget()
        self.rec_list.currentRowChanged.connect(self._rec_selected)
        left.addWidget(self.rec_list, 1)
        row = QHBoxLayout()
        for text, fn in (("Refresh", self._refresh_recordings), ("Replay", self._replay_selected),
                         ("Analyze", self._analyze_selected), ("Delete", self._delete_selected)):
            b = QPushButton(text)
            b.clicked.connect(fn)
            row.addWidget(b)
        left.addLayout(row)
        row = QHBoxLayout()
        row.addWidget(QLabel("Export:"))
        for fmt in ("CSV", "HDF5", "MIDI", "WAV"):
            b = QPushButton(fmt)
            b.clicked.connect(lambda _, f=fmt: self._export(f))
            row.addWidget(b)
        left.addLayout(row)
        lay.addLayout(left, 2)

        right = QVBoxLayout()
        right.addWidget(QLabel("Notes / labels for this recording"))
        self.rec_notes = QPlainTextEdit()
        right.addWidget(self.rec_notes, 1)
        save = QPushButton("Save note")
        save.clicked.connect(self._save_note)
        right.addWidget(save)

        box = QGroupBox("Replay")
        bl = QGridLayout(box)
        self.play_btn = QPushButton("⏸ Pause")
        self.play_btn.clicked.connect(self._play_pause)
        self.seek = QSlider(Qt.Orientation.Horizontal)
        self.seek.sliderReleased.connect(self._seek)
        self.speed = QComboBox()
        self.speed.addItems(["0.5×", "1×", "2×"])
        self.speed.setCurrentIndex(1)
        self.speed.currentTextChanged.connect(
            lambda t: self.engine.is_replay and self.engine.source.set_speed(float(t[:-1])))
        stop = QPushButton("Stop replay")
        stop.clicked.connect(self._disconnect)
        self.replay_lbl = QLabel("not replaying")
        bl.addWidget(self.play_btn, 0, 0)
        bl.addWidget(self.speed, 0, 1)
        bl.addWidget(stop, 0, 2)
        bl.addWidget(self.seek, 1, 0, 1, 3)
        bl.addWidget(self.replay_lbl, 2, 0, 1, 3)
        right.addWidget(box)
        lay.addLayout(right, 1)
        self._refresh_recordings()
        return w

    def _tab_analysis(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        row = QHBoxLayout()
        load = QPushButton("Load recorded CSV(s)...")
        load.clicked.connect(self._analyze_pick)
        self.report_btn = QPushButton("Open full HTML report")
        self.report_btn.setEnabled(False)
        self.report_btn.clicked.connect(self._open_report)
        self.an_label = QLabel("Load a recording to see its timing, noise and spectrum.")
        row.addWidget(load)
        row.addWidget(self.report_btn)
        row.addWidget(self.an_label, 1)
        lay.addLayout(row)
        split = QSplitter(Qt.Orientation.Vertical)
        self.an_plot = self._plot("Recorded analog channels", "ADC")
        self.an_plot.setXRange(0, 1)
        self.an_plot.enableAutoRange()
        self.an_hist = pg.PlotWidget(title="Timing histogram (interval between samples)")
        self.an_hist.setLabel("bottom", "ms")
        self.plots.append(self.an_hist)
        self.an_table = QTableWidget(0, 6)
        self.an_table.setHorizontalHeaderLabels(
            ["Channel", "noise σ", "SNR (dB)", "ENOB (bits)", "99% power below (Hz)", "power < 10 Hz"])
        self.an_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        for x in (self.an_plot, self.an_hist, self.an_table):
            split.addWidget(x)
        split.setSizes([330, 220, 300])
        lay.addWidget(split, 1)
        self.report_paths = []
        return w

    def _tab_phone(self):
        w = QWidget()
        lay = QHBoxLayout(w)
        left = QVBoxLayout()

        box = QGroupBox("Phone view")
        bl = QVBoxLayout(box)
        self.phone_on = QCheckBox("Serve the phone view on this network")
        self.phone_on.setChecked(config.WEB_ENABLED)
        self.phone_on.toggled.connect(self._phone_toggle)
        self.phone_ctl = QCheckBox("Allow the phone to control the app "
                                   "(connect, record, instrument, volume)")
        self.phone_ctl.setChecked(config.WEB_ALLOW_CONTROL)
        self.phone_ctl.toggled.connect(lambda on: setattr(self.phone, "allow_control", on))
        bl.addWidget(self.phone_on)
        bl.addWidget(self.phone_ctl)

        bl.addSpacing(8)
        bl.addWidget(QLabel("Open this address on the phone:"))
        self.phone_url = QLabel("—")
        self.phone_url.setFont(QFont("Segoe UI", 20, QFont.Weight.Bold))
        self.phone_url.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        self.phone_url.setOpenExternalLinks(True)
        bl.addWidget(self.phone_url)
        row = QHBoxLayout()
        copy = QPushButton("Copy link")
        copy.clicked.connect(self._phone_copy)
        row.addWidget(copy)
        row.addStretch(1)
        bl.addLayout(row)
        self.phone_other = QLabel("")
        self.phone_other.setWordWrap(True)
        self.phone_other.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        bl.addWidget(self.phone_other)
        self.phone_clients = QLabel("")
        self.phone_clients.setFont(QFont("Segoe UI", 11, QFont.Weight.Bold))
        bl.addWidget(self.phone_clients)
        left.addWidget(box)

        how = QGroupBox("How to open it")
        hl = QVBoxLayout(how)
        steps = QLabel(
            "1. Connect the phone to the <b>same Wi-Fi</b> as this PC.<br>"
            "2. Scan the QR code with the phone camera, or type the address in the browser.<br>"
            "3. Optional: browser menu → <b>Add to Home Screen</b> opens it full screen, like an app."
            "<br><br><b>Page does not load?</b><br>"
            "• When Windows asks, allow AirBeats on <b>Private networks</b>. If you missed it: "
            "Windows Security → Firewall → Allow an app through firewall.<br>"
            "• This PC's Wi-Fi must be a <b>Private</b> network (Settings → Network &amp; "
            "internet → Wi-Fi → your network).<br>"
            "• Guest / hotel / university Wi-Fi often blocks devices from reaching each "
            "other: use a phone hotspot or home Wi-Fi instead.")
        steps.setWordWrap(True)
        steps.setTextFormat(Qt.TextFormat.RichText)
        hl.addWidget(steps)
        left.addWidget(how)
        left.addStretch(1)
        lay.addLayout(left, 3)

        right = QVBoxLayout()
        self.qr = QrWidget()
        self.qr.setFixedSize(300, 300)
        right.addWidget(self.qr, 0, Qt.AlignmentFlag.AlignHCenter)
        cap = QLabel("Scan with the phone camera")
        cap.setAlignment(Qt.AlignmentFlag.AlignCenter)
        right.addWidget(cap)
        right.addStretch(1)
        lay.addLayout(right, 2)
        return w

    def _build_health(self):
        dock = QDockWidget("Health", self)
        dock.setFeatures(QDockWidget.DockWidgetFeature.DockWidgetMovable)
        w = QWidget()
        lay = QVBoxLayout(w)
        self.lights = {k: StatusLight(k) for k in
                       ("Serial link", "Sample rate", "Packet loss", "Sensors", "Audio",
                        "Calibration", "IMU", "KNN note gate", "Recording", "Phone view")}
        for l in self.lights.values():
            lay.addWidget(l)
        lay.addStretch(1)
        w.setMinimumWidth(210)
        dock.setWidget(w)
        self.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, dock)

    # =========================================================================
    # Data flow
    # =========================================================================
    def _tick(self):
        self._run_phone_commands()
        got = None
        for _ in range(2000):
            try:
                p = self.engine.queue.get_nowait()
            except queue.Empty:
                break
            self._append(p)
            if self.wizard is not None:
                self.wizard.feed(p)
            got = p
        if got is None:
            return
        self.last = got
        tab = self.tabs.currentIndex()
        if tab == 0:
            self._draw_acquisition()
        elif tab == 1:
            self._draw_signal()
        elif tab == 2:
            self._draw_orientation(got)
        elif tab == 3:
            self._draw_music(got)
        if self.perf is not None and self.perf.isVisible():
            self.perf.update_state(got, list(self.engine.mapping._finger_active))
        if (self.phone.running and time.monotonic() - self._phone_sent
                >= 1.0 / config.WEB_UPDATE_HZ and self.phone.clients):
            self._publish_phone()

    def _append(self, p):
        b = self.buf
        b["t"].append(p.get("host_time", 0.0))
        adc = [p["pressure"]] + list(p["flex"])
        pct = [p.get("pressure_pct", 0)] + list(p.get("flex_pct") or [0] * 4)
        filt = ([p.get("pressure_filtered")] + list(p["flex_filtered"])
                if p.get("flex_filtered") else pct)
        for i in range(5):
            b[f"a{i}"].append(adc[i])
            b[f"pct{i}"].append(pct[i] * 100)
            b[f"filt{i}"].append(filt[i] * 100)
        for i in range(3):
            b[f"acc{i}"].append(p["accelerometer"][i])
            b[f"gyr{i}"].append(p["gyroscope"][i])

    def _window(self, *keys):
        t = np.array(self.buf["t"])
        if len(t) == 0:
            return None, []
        x = t - t[-1]
        m = x >= -HISTORY_S
        return x[m], [np.array(self.buf[k])[m] for k in keys]

    def _draw_acquisition(self):
        x, ys = self._window(*[f"a{i}" for i in range(5)],
                             *[f"acc{i}" for i in range(3)], *[f"gyr{i}" for i in range(3)])
        if x is None:
            return
        for c, y in zip(self.curves_a + self.curves_acc + self.curves_gyr, ys):
            c.setData(x, y)

    def _draw_signal(self):
        i = self.sig_channel.currentIndex()
        x, (raw, filt, adc) = self._window(f"pct{i}", f"filt{i}", f"a{i}")
        if x is None:
            return
        self.c_raw.setData(x, raw)
        self.c_filt.setData(x, filt)
        seg = adc[-256:]
        if len(seg) >= 32:
            seg = (seg - seg.mean()) * np.hanning(len(seg))
            mag = 20 * np.log10(np.abs(np.fft.rfft(seg)) + 1e-6)
            f = np.fft.rfftfreq(len(seg), 1.0 / self.engine.rate_hz)
            self.c_fft.setData(f, mag)
        self.cut_slider.setMaximum(int(0.45 * self.engine.rate_hz))

    def _draw_orientation(self, p):
        roll, pitch = p.get("roll", 0.0), p.get("pitch", 0.0)
        self.g_roll.set_value(roll)
        self.g_pitch.set_value(pitch)
        self.cube.set_angles(roll, pitch)
        self.orient_info.setText(
            f"yaw (gyro, drifts) {p.get('yaw_gyro', 0):+.0f}°   |   "
            f"angular speed {p.get('gyro_magnitude', 0):.0f}°/s   |   "
            f"{'moving' if p.get('is_moving') else 'still'}")

    def _draw_music(self, p):
        m = self.engine.mapping
        ms = p.get("musical_state", {})
        notes = [m._midi_note_for_finger(i, 0) for i in range(4)]
        fl = p.get("sensor_floating") or [False] * 5
        labels = ["no sensor" if fl[i + 1] else note_name(n) for i, n in enumerate(notes)]
        self.hand.set_state(p.get("flex_pct") or [0] * 4, list(m._finger_active),
                            labels, ms.get("knn_probs"))
        self.gesture.set_state(p.get("gesture_name", "UNKNOWN"),
                               p.get("gesture_confidence", 0.0),
                               p.get("gesture_candidate", ""))
        held = ms.get("held_notes", [])
        self.piano.set_state(held, notes)
        self.m_labels["Mode"].setText(ms.get("mode", "—"))
        self.m_labels["Scale"].setText(
            "Für Elise notes" if config.FINGER_NOTES_MIDI and not m.tilt_scales
            else ms.get("scale", "—"))
        self.m_labels["Octave shift"].setText(f"{ms.get('octave_shift', 0):+d}")
        self.m_labels["Notes playing"].setText(" ".join(note_name(n) for n in held) or "—")
        self.bend_bar.setValue(ms.get("pitch_bend", 0))
        self.mod_bar.setValue(ms.get("modulation", 0))
        self.vel_bar.setValue(int(p.get("pressure_pct", 0) * 100))
        probs = ms.get("knn_probs")
        for i, b in enumerate(self.knn_bars):
            b.setValue(int(probs[i] * 100) if probs else 0)
        self.knn_state.setText(
            f"Gate ON: a note needs ≥ {config.KNN_PLAY_PROBABILITY * 100:.0f}% here."
            if probs else ("Gate OFF (untick → tick 'KNN note gate')." if self.engine.knn.trained
                           else "Not trained: Tools → Train KNN note detector."))

    # =========================================================================
    # Slow refresh: readouts, quality table, health lights, replay slider
    # =========================================================================
    def _slow_tick(self):
        e = self.engine
        src = e.source
        stats = src.stats.snapshot() if src is not None else None
        if stats:
            r = self.readouts
            r["Sampling rate"].setText(f"{stats['rate_hz']:.1f} Hz")
            r["Packet loss"].setText(f"{stats['loss_pct']:.2f} % ({stats['lost']})")
            r["Corrupted"].setText(f"{stats['corrupt_pct']:.2f} % ({stats['corrupted']})")
            r["Jitter σ"].setText(f"{stats['jitter_ms']:.3f} ms")
            r["Format"].setText(getattr(src, "protocol", "—"))
            nbytes = getattr(src, "bytes_received", 0)
            prev = getattr(self, "_prev_bytes", nbytes)
            r["Throughput"].setText("—" if e.is_replay else
                                    f"{(nbytes - prev) * 5 / 1000:.2f} kB/s")
            self._prev_bytes = nbytes
        self._update_quality()
        self._update_health(stats)
        self._update_phone_panel()
        if self.phone.running:
            self._publish_phone(stats)
        if e.is_replay:
            s = e.source
            if not self.seek.isSliderDown():
                self.seek.setRange(0, max(1, s.length))
                self.seek.setValue(s.position)
            pos_s = s.duration_s * s.position / max(1, s.length)
            self.replay_lbl.setText(f"{os.path.basename(s.path)}   {pos_s:.1f} / "
                                    f"{s.duration_s:.1f} s" + ("   (finished)" if s.finished else ""))
            self.play_btn.setText("▶ Play" if s.paused else "⏸ Pause")
        self.connect_btn.setText("Disconnect" if e.status in ("live", "replay", "connecting")
                                 else "Connect")
        self.rec_btn.setText("■ Stop" if e.logger.is_recording else "● Record")
        detail = self.lights["Serial link"].text.text()
        self.statusBar().showMessage(e.status if detail == e.status else f"{e.status}  ·  {detail}")

    def _update_quality(self):
        if self.last is None:
            return
        n = int(2 * self.engine.rate_hz)
        p = self.last
        volts = p.get("analog_volts", [0] * 5)
        ohms = p.get("analog_ohms", [0] * 5)
        cal = self.engine.cal
        for i in range(5):
            x = np.array(self.buf[f"a{i}"])[-n:]
            noise = float(np.std(np.diff(x, 2)) / math.sqrt(6)) if len(x) > 4 else 0.0
            span = abs(cal.flex[i - 1].range_adc) if i else config.ADC_MAX
            snr = 20 * math.log10(span / noise) if noise > 0 and span > 0 else float("inf")
            recent = x[-max(1, n // 4):]
            # 0 V is normal for an unpressed FSR, so pressure only warns at 1023
            sat = len(recent) and ((i and recent.min() <= 2)
                                   or recent.max() >= config.ADC_MAX - 2)
            used = f"{x.min():.0f}–{x.max():.0f}" if len(x) else "—"
            floating = (p.get("sensor_floating") or [False] * 5)[i]
            status, col = (("NOTHING CONNECTED (muted)", RED) if floating else
                           ("SATURATED (0/1023): wire?", RED) if sat else
                           ("noisy", YELLOW) if snr < 20 else ("OK", GREEN))
            vals = [str(int(x[-1])) if len(x) else "—", f"{volts[i]:.3f} V",
                    format_ohms(ohms[i]), f"{noise:.2f}",
                    "∞" if math.isinf(snr) else f"{snr:.1f} dB", used, status]
            for j, v in enumerate(vals):
                item = QTableWidgetItem(v)
                if j == 6:
                    item.setForeground(QColor(col))
                self.quality.setItem(i, j, item)

    def _update_health(self, stats):
        e, L = self.engine, self.lights
        st = e.status
        text = e.status_text or st
        if st == "live" and e.source is not None:
            text = f"{e.source.port} · {e.rate_hz} Hz · {e.source.protocol}"
        L["Serial link"].set({"live": GREEN, "replay": YELLOW, "connecting": YELLOW,
                              "failed": RED}.get(st, GREY), text)
        if stats and st in ("live", "replay"):
            dev = abs(stats["rate_hz"] - e.rate_hz) / e.rate_hz if st == "live" else 0
            L["Sample rate"].set(GREEN if dev < 0.05 else YELLOW if dev < 0.2 else RED,
                                 f"{stats['rate_hz']:.1f} Hz (target {e.rate_hz})")
            lp = stats["loss_pct"] + stats["corrupt_pct"]
            L["Packet loss"].set(GREEN if lp < 1 else YELLOW if lp < 5 else RED,
                                 f"lost {stats['loss_pct']:.1f} %, corrupt {stats['corrupt_pct']:.1f} %")
        else:
            L["Sample rate"].set(GREY, "no data")
            L["Packet loss"].set(GREY, "no data")
        fl = (self.last or {}).get("sensor_floating")
        if fl is None or st not in ("live", "replay"):
            L["Sensors"].set(GREY, "no data")
        elif any(fl):
            bad = [n for n, f in zip(ANALOG, fl) if f]
            L["Sensors"].set(RED, "nothing connected: " + ", ".join(bad)
                             + (" (muted)" if config.FLOATING_GUARD else " (guard OFF)"))
        else:
            L["Sensors"].set(GREEN, "all 5 analog channels connected")
        L["Audio"].set(GREEN if e.synth.is_running else RED,
                       f"{e.synth.instrument_name}, {e.synth.active_note_count} voices"
                       if e.synth.is_running else "no audio device")
        ranges = [abs(f.range_adc) for f in e.cal.flex]
        calibrated = all(f.is_calibrated for f in e.cal.flex)
        L["Calibration"].set(RED if not calibrated else YELLOW if min(ranges) < 12 else GREEN,
                             "not calibrated: Tools → Calibration" if not calibrated else
                             "ranges " + ", ".join(f"{r:.0f}" for r in ranges))
        if not config.IMU_CONNECTED:
            L["IMU"].set(YELLOW, "disabled in config (IMU_CONNECTED)")
        elif self.last is not None:
            mag = self.last.get("accel_magnitude", 0)
            L["IMU"].set(GREEN if 0.7 < mag < 1.3 else RED,
                         f"|a| = {mag:.2f} g" + ("" if mag else " (all zeros: wiring)"))
        else:
            L["IMU"].set(GREY, "no data")
        if e.knn.trained:
            L["KNN note gate"].set(GREEN if config.KNN_ENABLED else YELLOW,
                                   f"{len(e.knn.X)} points, {'on' if config.KNN_ENABLED else 'off'}")
        else:
            L["KNN note gate"].set(GREY, "not trained")
        L["Recording"].set(RED if e.logger.is_recording else GREY,
                           f"{e.logger.rows_written} rows" if e.logger.is_recording else "idle")
        ph = self.phone
        if ph.running:
            n = len(ph.clients)
            L["Phone view"].set(GREEN if n else YELLOW,
                                f"{n} phone{'s' * (n != 1)} watching" if n
                                else (self._phone_urls or ["starting"])[0])
        else:
            L["Phone view"].set(RED if ph.error else GREY,
                                f"could not start: {ph.error}" if ph.error else "off")

    # =========================================================================
    # Phone view (gui/phone_server.py serves it; this side feeds and obeys it)
    # =========================================================================
    def _phone_toggle(self, on):
        if on:
            if not self.phone.start():
                QMessageBox.warning(self, "Phone view",
                                    f"Could not open a network port for the phone view.\n"
                                    f"{self.phone.error}")
                self.phone_on.blockSignals(True)
                self.phone_on.setChecked(False)
                self.phone_on.blockSignals(False)
        else:
            self.phone.stop()
        self._phone_urls_at = 0.0
        self._update_phone_panel()

    def _update_phone_panel(self):
        ph = self.phone
        if not ph.running:
            self._phone_urls = []
            self.phone_url.setText("Phone view is off" if not ph.error
                                   else f"Could not start ({ph.error})")
            self.phone_other.setText("")
            self.phone_clients.setText("")
            self.qr.set_text(None)
            return
        now = time.monotonic()
        if now - self._phone_urls_at > 3.0:          # Wi-Fi may change: re-check
            self._phone_urls_at = now
            urls = ph.urls()
            if urls != self._phone_urls:
                self._phone_urls = urls
                self.phone_url.setText(f'<a href="{urls[0]}">{urls[0]}</a>')
                self.phone_other.setText(
                    "Other addresses of this PC (if the first one does not load): "
                    + "   ".join(urls[1:]) if len(urls) > 1 else "")
                self.qr.set_text(urls[0])
        clients = ph.clients
        self.phone_clients.setText(
            f"● {len(clients)} phone{'s' * (len(clients) != 1)} connected: {', '.join(clients)}"
            if clients else "○ No phone connected yet")
        self.phone_clients.setStyleSheet(f"color:{GREEN if clients else GREY}")

    def _phone_copy(self):
        if self._phone_urls:
            QApplication.clipboard().setText(self._phone_urls[0])
            self.statusBar().showMessage("Phone link copied", 2000)

    def _phone_state(self, stats=None) -> dict:
        e, m = self.engine, self.engine.mapping
        p = self.last if e.status in ("live", "replay") else None
        p = p or {}
        ms = p.get("musical_state") or {}
        fl = p.get("sensor_floating") or [False] * 5
        pct = p.get("flex_pct") or [0.0] * 4
        probs = ms.get("knn_probs")
        if stats is None and e.source is not None:
            stats = e.source.stats.snapshot()
        live = e.status in ("live", "replay") and stats
        return {
            "status": e.status,
            "status_text": self.lights["Serial link"].text.text(),
            "has_data": bool(p),
            "control": self.phone.allow_control,
            "fingers": [{"pct": float(pct[i]), "active": bool(m._finger_active[i]),
                         "note": int(m._midi_note_for_finger(i, 0)),
                         "knn": float(probs[i]) if probs else None,
                         "floating": bool(fl[i + 1])} for i in range(4)],
            "pressure": float(p.get("pressure_pct", 0) or 0),
            "held": [int(n) for n in ms.get("held_notes", [])],
            "gesture": p.get("gesture_name", ""),
            "mode": ms.get("mode", ""),
            "scale": ("Für Elise notes" if config.FINGER_NOTES_MIDI and not m.tilt_scales
                      else ms.get("scale", m.scale_name)),
            "scale_choice": self.scale_box.currentText(),
            "octave": int(ms.get("octave_shift", 0)),
            "bend": int(ms.get("pitch_bend", 0)),
            "mod": int(ms.get("modulation", 0)),
            "roll": float(p.get("roll", 0.0)),
            "pitch": float(p.get("pitch", 0.0)),
            "yaw": float(p.get("yaw_gyro", 0.0)),
            "gyro": float(p.get("gyro_magnitude", 0.0)),
            "accel": float(p.get("accel_magnitude", 0.0)),
            "moving": bool(p.get("is_moving")),
            "instrument": e.synth.instrument_name,
            "volume": self.volume.value(),
            "tilt": self.tilt.isChecked(),
            "recording": e.logger.is_recording,
            "rows": e.logger.rows_written if e.logger.is_recording else 0,
            "link": {"rate": stats["rate_hz"], "loss": stats["loss_pct"],
                     "corrupt": stats["corrupt_pct"]} if live else None,
            "health": [{"name": k, "color": l.color, "text": l.text.text()}
                       for k, l in self.lights.items()],
        }

    def _publish_phone(self, stats=None):
        self._phone_sent = time.monotonic()
        try:
            self.phone.publish(self._phone_state(stats))
        except Exception as ex:                  # never let the phone break the GUI
            print(f"[Phone] Could not build the phone state: {ex!r}")

    def _run_phone_commands(self):
        """Run commands the phone sent, here on the Qt thread. They go through
        the same widgets as a click, so the window stays in step."""
        for _ in range(50):
            try:
                cmd, val = self.phone.commands.get_nowait()
            except queue.Empty:
                return
            try:
                self._phone_command(cmd, val)
            except Exception as ex:
                print(f"[Phone] Command {cmd!r} failed: {ex!r}")

    def _phone_command(self, cmd, val):
        e = self.engine
        active = e.status in ("live", "replay", "connecting")
        if cmd == "connect" and not active:
            self._toggle_connect()
        elif cmd == "disconnect" and active:
            self._disconnect()
        elif cmd == "record" and bool(val) != e.logger.is_recording:
            self._toggle_record()
        elif cmd == "instrument" and val in INSTRUMENT_NAMES:
            self.inst_box.setCurrentText(val)
        elif cmd == "scale" and val in SCALE_NAMES:
            self.scale_box.setCurrentText(val)
        elif cmd == "volume":
            self.volume.setValue(int(max(0, min(100, float(val)))))
        elif cmd == "tone":
            self._test_tone()
        elif cmd == "rezero":
            self._rezero()
        elif cmd == "panic":
            if e.midi is not None:
                e.midi.all_notes_off()
            e.mapping.reset()
        elif cmd == "tilt":
            self.tilt.setChecked(bool(val))

    # =========================================================================
    # Actions
    # =========================================================================
    def _refresh_ports(self):
        cur = self.port.currentData() or config.SERIAL_PORT
        self.port.clear()
        ports = list_ports()
        for dev, desc in ports:
            self.port.addItem(f"{dev} — {desc}", dev)
        if not ports:
            self.port.addItem(f"{config.SERIAL_PORT} (not found)", config.SERIAL_PORT)
        i = self.port.findData(cur)
        # prefer an Arduino if the configured port is missing
        if i < 0:
            i = next((k for k, (_, d) in enumerate(ports) if "arduino" in d.lower()
                      or "ch340" in d.lower()), 0)
        self.port.setCurrentIndex(max(0, i))

    def _toggle_connect(self):
        if self.engine.status in ("live", "replay", "connecting"):
            self._disconnect()
        else:
            self.engine.connect_serial(self.port.currentData(),
                                       int(self.rate.currentText().split()[0]),
                                       self.proto.currentText())

    def _disconnect(self):
        self.engine.disconnect()
        self.replay_lbl.setText("not replaying")

    def _toggle_record(self):
        lg = self.engine.logger
        if lg.is_recording:
            lg.stop()
            self._refresh_recordings()
        else:
            lg.start()

    def _set_filter(self, name):
        self.engine.apply_filter(name)
        if self.filter_box2.currentText() != name:
            self.filter_box2.setCurrentText(name)

    def _test_tone(self):
        s = self.engine.synth
        if s.is_running:
            s.note_on(60, 100)
            QTimer.singleShot(1000, lambda: s.note_off(60))

    def _rezero(self):
        self.engine.fusion.recapture_reference()
        self.statusBar().showMessage("Hold the hand still in the neutral pose for 1 s...", 3000)

    def _need_data(self) -> bool:
        if self.engine.status not in ("live", "replay"):
            QMessageBox.information(self, "AirBeats", "Connect the glove first.")
            return False
        return True

    def _calibrate(self):
        if self._need_data():
            self._run_wizard(CalibrationWizard(self.engine, self))

    def _train_knn(self):
        if self._need_data():
            self._run_wizard(KnnWizard(self.engine, self))

    def _run_wizard(self, dlg):
        self.wizard = dlg
        dlg.exec()
        self.wizard = None

    def _settings(self):
        SettingsDialog(self).exec()
        self.rate.setCurrentText(f"{config.SAMPLE_RATE_HZ} Hz")
        self.proto.setCurrentText(config.SERIAL_PROTOCOL)
        self.knn_box.setChecked(config.KNN_ENABLED)
        self.volume.setValue(int(config.DEFAULT_VOLUME * 100))
        i = self.port.findData(config.SERIAL_PORT)
        if i >= 0:
            self.port.setCurrentIndex(i)

    def _performance(self):
        if self.perf is None:
            self.perf = PerformanceWindow()
        self.perf.showFullScreen()

    # --- recordings ----------------------------------------------------------
    def _recordings(self):
        d = config.RECORDING_DIR
        return sorted((f for f in os.listdir(d) if f.endswith(".csv")), reverse=True)

    def _refresh_recordings(self):
        self.rec_list.clear()
        for f in self._recordings():
            path = os.path.join(config.RECORDING_DIR, f)
            self.rec_list.addItem(f"{f}   ({os.path.getsize(path) / 1024:.0f} kB)")

    def _selected(self):
        i = self.rec_list.currentRow()
        files = self._recordings()
        if 0 <= i < len(files):
            return os.path.join(config.RECORDING_DIR, files[i])
        QMessageBox.information(self, "Recordings", "Select a recording first.")
        return None

    def _notes(self) -> dict:
        try:
            with open(NOTES_FILE, encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}

    def _rec_selected(self, i):
        files = self._recordings()
        if 0 <= i < len(files):
            self.rec_notes.setPlainText(self._notes().get(files[i], ""))

    def _save_note(self):
        path = self._selected()
        if path:
            notes = self._notes()
            notes[os.path.basename(path)] = self.rec_notes.toPlainText()
            with open(NOTES_FILE, "w", encoding="utf-8") as f:
                json.dump(notes, f, indent=2)

    def _replay_selected(self):
        path = self._selected()
        if path:
            self._start_replay(path)

    def _open_replay(self):
        path, _ = QFileDialog.getOpenFileName(self, "Replay a recording", config.RECORDING_DIR,
                                              "CSV (*.csv)")
        if path:
            self._start_replay(path)

    def _start_replay(self, path):
        src = self.engine.open_replay(path)
        if src is None:
            QMessageBox.warning(self, "Replay", "That recording has no usable rows.")
            return
        src.set_speed(float(self.speed.currentText()[:-1]))
        self.buf = {k: collections.deque(maxlen=MAXLEN) for k in self.buf}

    def _play_pause(self):
        if self.engine.is_replay:
            s = self.engine.source
            s.set_paused(not s.paused)
            if s.paused and self.engine.midi:
                self.engine.midi.all_notes_off()
                self.engine.mapping.reset()

    def _seek(self):
        if self.engine.is_replay:
            self.engine.source.seek(self.seek.value())
            if self.engine.midi:
                self.engine.midi.all_notes_off()
            self.engine.mapping.reset()

    def _delete_selected(self):
        path = self._selected()
        if path and QMessageBox.question(
                self, "Delete", f"Delete {os.path.basename(path)}?") == QMessageBox.StandardButton.Yes:
            os.remove(path)
            self._refresh_recordings()

    def _export(self, fmt):
        path = self._selected()
        if not path:
            return
        ext = {"CSV": "csv", "HDF5": "h5", "MIDI": "mid", "WAV": "wav"}[fmt]
        base = os.path.splitext(path)[0] + "." + ext
        dst, _ = QFileDialog.getSaveFileName(self, f"Export {fmt}", base, f"{fmt} (*.{ext})")
        if not dst:
            return
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            if fmt == "CSV":
                rec.export_csv(path, dst)
            elif fmt == "HDF5":
                rec.export_hdf5(path, dst)
            else:
                events, _ = rec.render_notes(path, self.engine.cal, self.engine.knn)
                if fmt == "MIDI":
                    rec.export_midi(path, dst, events)
                else:
                    rec.export_wav(path, dst, self.engine.synth.instrument_name, events)
            msg = f"Saved {dst}"
            if fmt in ("MIDI", "WAV"):
                msg += f"\n{sum(1 for e in events if e[1] == 'on')} notes"
            QMessageBox.information(self, "Export", msg)
        except Exception as ex:
            QMessageBox.warning(self, "Export failed", str(ex))
        finally:
            QApplication.restoreOverrideCursor()

    # --- analysis --------------------------------------------------------------
    def _analyze_selected(self):
        path = self._selected()
        if path:
            self._analyze([path])

    def _analyze_pick(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "Recordings to analyze",
                                                config.RECORDING_DIR, "CSV (*.csv)")
        if paths:
            self._analyze(paths)

    def _analyze(self, paths):
        from analysis import analyze as an
        self.tabs.setCurrentIndex(5)
        recd = an.load(paths[0])
        if len(recd["t_s"]) < 10:
            QMessageBox.warning(self, "Analysis", "Not enough samples in that file.")
            return
        tm = an.timing(recd)
        self.an_plot.clear()
        for i, c in enumerate(an.CHANNELS[:5]):
            self.an_plot.plot(recd["t_s"], recd["x"][c], pen=pg.mkPen(COLORS[i], width=1), name=c)
        self.an_plot.setLabel("bottom", "seconds")
        self.an_plot.autoRange()
        self.an_hist.clear()
        if len(tm["dt"]):
            m = float(np.mean(tm["dt"]))
            lo, hi = min(tm["dt"].min(), m - 0.5), max(tm["dt"].max(), m + 0.5)
            y, edges = np.histogram(tm["dt"], bins=50, range=(lo, hi))
            self.an_hist.addItem(pg.BarGraphItem(x0=edges[:-1], x1=edges[1:], height=y,
                                                 brush="#3498db"))
        self.an_label.setText(
            f"{recd['name']}: {tm['n']} samples, {tm['duration_s']:.1f} s, "
            f"{tm['fs']:.2f} Hz, jitter σ {tm['jitter_ms']:.3f} ms, lost {tm['lost']} "
            f"({tm['loss_pct']:.2f} %) — {tm['seq_source']}")
        self.an_table.setRowCount(len(an.CHANNELS))
        for i, (c, u) in enumerate(zip(an.CHANNELS, an.UNITS)):
            s = an.noise_stats(recd["x"][c], i < 5)
            _, _, f99, below = an.spectrum(recd["x"][c], tm["fs"])
            vals = [c, f"{s['noise']:.4f} {u}",
                    "∞" if math.isinf(s["snr_db"]) else f"{s['snr_db']:.1f}",
                    "—" if s["enob"] is None else f"{s['enob']:.2f}",
                    f"{f99:.2f}", f"{below:.1f} %"]
            for j, v in enumerate(vals):
                self.an_table.setItem(i, j, QTableWidgetItem(v))
        self.report_paths = paths
        self.report_btn.setEnabled(True)

    def _open_report(self):
        from analysis import analyze as an
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            out = an.build_report(self.report_paths, os.path.join(config.BASE_DIR, "reports"))
        finally:
            QApplication.restoreOverrideCursor()
        QDesktopServices.openUrl(QUrl.fromLocalFile(out))

    # =========================================================================
    # Theme / close
    # =========================================================================
    def apply_theme(self, dark: bool):
        self.dark = dark
        app = QApplication.instance()
        app.setStyle("Fusion")
        pal = QPalette()
        if dark:
            for role, col in [(QPalette.ColorRole.Window, "#1e2129"),
                              (QPalette.ColorRole.WindowText, "#e8e8e8"),
                              (QPalette.ColorRole.Base, "#15171d"),
                              (QPalette.ColorRole.AlternateBase, "#23262e"),
                              (QPalette.ColorRole.Text, "#e8e8e8"),
                              (QPalette.ColorRole.Button, "#2a2e38"),
                              (QPalette.ColorRole.ButtonText, "#e8e8e8"),
                              (QPalette.ColorRole.Highlight, "#3498db"),
                              (QPalette.ColorRole.HighlightedText, "#ffffff"),
                              (QPalette.ColorRole.ToolTipBase, "#2a2e38"),
                              (QPalette.ColorRole.ToolTipText, "#e8e8e8")]:
                pal.setColor(role, QColor(col))
        else:
            for role, col in [(QPalette.ColorRole.Window, "#f3f4f7"),
                              (QPalette.ColorRole.WindowText, "#1e2129"),
                              (QPalette.ColorRole.Base, "#ffffff"),
                              (QPalette.ColorRole.AlternateBase, "#eef0f4"),
                              (QPalette.ColorRole.Text, "#1e2129"),
                              (QPalette.ColorRole.Button, "#e6e8ee"),
                              (QPalette.ColorRole.ButtonText, "#1e2129"),
                              (QPalette.ColorRole.Highlight, "#2d7dd2"),
                              (QPalette.ColorRole.HighlightedText, "#ffffff"),
                              (QPalette.ColorRole.ToolTipBase, "#ffffff"),
                              (QPalette.ColorRole.ToolTipText, "#1e2129")]:
                pal.setColor(role, QColor(col))
        app.setPalette(pal)
        bg, fg = ("#15171d", "#cfd3dc") if dark else ("#ffffff", "#333333")
        for p in self.plots:
            p.setBackground(bg)
            for ax in ("left", "bottom"):
                p.getAxis(ax).setPen(fg)
                p.getAxis(ax).setTextPen(fg)
        if hasattr(self, "dark_act"):
            self.dark_act.setChecked(dark)

    def closeEvent(self, e):
        self.fast.stop()
        self.slow.stop()
        self.phone.stop()
        self.engine.shutdown()
        if self.perf is not None:
            self.perf.close()
        super().closeEvent(e)


def _app_icon_png(size: int = 192) -> bytes:
    """Home-screen icon for the phone view (iOS needs a PNG), drawn with Qt."""
    img = QImage(size, size, QImage.Format.Format_ARGB32)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    g = QLinearGradient(0, 0, size, size)
    g.setColorAt(0, QColor("#4f8cff"))
    g.setColorAt(1, QColor("#8b5cf6"))
    p.fillRect(img.rect(), g)
    k = size / 96
    pts = [(18, 56), (30, 40), (42, 64), (54, 28), (66, 56), (78, 48)]
    path = QPainterPath(QPointF(pts[0][0] * k, pts[0][1] * k))
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        path.cubicTo(QPointF((x0 + 6) * k, y0 * k), QPointF((x1 - 6) * k, y1 * k),
                     QPointF(x1 * k, y1 * k))
    pen = QPen(QColor("#ffffff"), 6 * k)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    p.drawPath(path)
    p.end()
    data = QByteArray()
    buf = QBuffer(data)
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(buf, "PNG")
    buf.close()
    return bytes(data)
