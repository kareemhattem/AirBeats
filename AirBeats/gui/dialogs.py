# =============================================================================
# AirBeats — dialogs
#   CalibrationWizard  step-by-step flex calibration with live readings
#   KnnWizard          records labelled hand poses and trains the note gate
#   SettingsDialog     edit config values, save / load named profiles
#   PerformanceWindow  full-screen view for live demos
# The main window calls feed(packet) on an open wizard for every packet.
# =============================================================================

import json
import os

import numpy as np
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QFont
from PyQt6.QtWidgets import (QDialog, QLabel, QPushButton, QProgressBar,
                             QVBoxLayout, QHBoxLayout, QGridLayout, QTableWidget,
                             QTableWidgetItem, QMessageBox, QFormLayout, QLineEdit,
                             QDoubleSpinBox, QSpinBox, QCheckBox, QComboBox,
                             QInputDialog, QWidget, QScrollArea)

import config
from gesture_recognition.note_knn import TRAINING_POSES
from processing.units import format_ohms
from gui.widgets import HandWidget, note_name


def _big(text="", size=15, bold=True):
    lbl = QLabel(text)
    lbl.setFont(QFont("Segoe UI", size, QFont.Weight.Bold if bold else QFont.Weight.Normal))
    lbl.setWordWrap(True)
    return lbl


# =============================================================================
class CalibrationWizard(QDialog):
    SAMPLE_S = 2.0

    def __init__(self, engine, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Flex calibration")
        self.setMinimumWidth(520)
        self.engine = engine
        self.steps = [(i, pose) for i in range(4) for pose in ("straight", "bent")]
        self.step = 0
        self.values = {}          # (finger, pose) -> median ADC
        self.collecting = False
        self.samples = []

        self.title = _big(size=18)
        self.instr = _big(size=12, bold=False)
        self.live = _big(size=26)
        self.live.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.progress = QProgressBar()
        self.steps_bar = QProgressBar()
        self.steps_bar.setRange(0, len(self.steps))
        self.steps_bar.setFormat("step %v / %m")
        self.btn = QPushButton("Sample (2 s)")
        self.btn.clicked.connect(self._start_sampling)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        self.table = QTableWidget(4, 4)
        self.table.setHorizontalHeaderLabels(["Straight", "Bent", "Range", "Direction"])
        self.table.setVerticalHeaderLabels([f"Flex{i + 1}" for i in range(4)])
        self.table.hide()

        lay = QVBoxLayout(self)
        for w in (self.steps_bar, self.title, self.instr, self.live, self.progress, self.table):
            lay.addWidget(w)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(cancel)
        row.addWidget(self.btn)
        lay.addLayout(row)
        self.engine.mute(True)
        self._show_step()

    def _show_step(self):
        self.steps_bar.setValue(self.step)
        if self.step >= len(self.steps):
            self._show_summary()
            return
        finger, pose = self.steps[self.step]
        self.title.setText(f"Finger {finger + 1}: {'STRAIGHTEN' if pose == 'straight' else 'BEND'} it")
        self.instr.setText(
            f"Hold finger {finger + 1} completely straight, then click Sample."
            if pose == "straight" else
            f"Bend finger {finger + 1} as far as it goes, hold it, then click Sample.")
        self.progress.setValue(0)
        self.btn.setEnabled(True)

    def _start_sampling(self):
        if self.step >= len(self.steps):
            self._save()
            return
        self.samples = []
        self.collecting = True
        self.btn.setEnabled(False)

    def feed(self, packet):
        if self.step >= len(self.steps):
            return
        finger, _ = self.steps[self.step]
        adc = packet["flex"][finger]
        v = packet.get("analog_volts", [0] * 5)[finger + 1]
        r = packet.get("analog_ohms", [0] * 5)[finger + 1]
        self.live.setText(f"{adc} ADC   {v:.2f} V   {format_ohms(r)}")
        if not self.collecting:
            return
        self.samples.append(adc)
        need = max(10, int(self.SAMPLE_S * self.engine.rate_hz))
        self.progress.setValue(int(100 * len(self.samples) / need))
        if len(self.samples) >= need:
            self.collecting = False
            m = config.FLEX_RAIL_MARGIN_ADC
            good = [x for x in self.samples if m < x < config.ADC_MAX - m]
            if not good:
                QMessageBox.warning(self, "Loose wire",
                                    f"Flex{finger + 1} read {adc} (at the rail) the whole time. "
                                    "Check its wire, then sample again.")
                self._show_step()
                return
            self.values[self.steps[self.step]] = float(np.median(good))
            self.step += 1
            self._show_step()

    def _show_summary(self):
        self.title.setText("Calibration summary")
        self.instr.setText("Click Save to use these values (all four sensors are replaced).")
        self.live.hide()
        self.progress.hide()
        self.table.show()
        for i in range(4):
            s, b = self.values[(i, "straight")], self.values[(i, "bent")]
            rng = b - s
            for j, txt in enumerate([f"{s:.1f}", f"{b:.1f}", f"{rng:+.1f}",
                                     "increases" if rng > 0 else "decreases"]):
                self.table.setItem(i, j, QTableWidgetItem(txt))
        small = [i + 1 for i in range(4)
                 if abs(self.values[(i, "bent")] - self.values[(i, "straight")]) < 12]
        if small:
            self.instr.setText(self.instr.text() + f"\nSmall range on Flex{small}: "
                               "those fingers will be touchy.")
        self.btn.setText("Save")
        self.btn.setEnabled(True)

    def _save(self):
        for i in range(4):
            self.engine.cal.set_flex_straight(i, self.values[(i, "straight")])
            self.engine.cal.set_flex_bent(i, self.values[(i, "bent")])
        self.engine.cal.save(config.CALIBRATION_FILE)
        self.accept()

    def done(self, r):
        self.engine.mute(False)
        super().done(r)


# =============================================================================
class KnnWizard(QDialog):
    RECORD_S = 3.0
    SETTLE_SHARE = 0.25      # first quarter = moving into the pose, dropped

    def __init__(self, engine, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Train the KNN note detector")
        self.setMinimumWidth(560)
        self.engine = engine
        self.pose = 0
        self.X, self.Y, self.P = [], [], []
        self.collecting = False
        self.buf = []

        self.title = _big(size=17)
        self.instr = _big(size=11, bold=False)
        self.instr.setText("Hold each pose while it records (3 s). A note will then only "
                           "start when the hand shape looks like a real press. "
                           "Notes are muted during training.")
        self.hand = HandWidget()
        self.progress = QProgressBar()
        self.poses_bar = QProgressBar()
        self.poses_bar.setRange(0, len(TRAINING_POSES))
        self.poses_bar.setFormat("pose %v / %m")
        self.result = QLabel("")
        self.result.setWordWrap(True)
        self.btn = QPushButton("Record pose")
        self.btn.clicked.connect(self._record)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        clear = QPushButton("Delete saved training")
        clear.clicked.connect(self._clear)

        lay = QVBoxLayout(self)
        for w in (self.instr, self.poses_bar, self.title, self.hand, self.progress, self.result):
            lay.addWidget(w)
        row = QHBoxLayout()
        row.addWidget(clear)
        row.addStretch(1)
        row.addWidget(cancel)
        row.addWidget(self.btn)
        lay.addLayout(row)
        self.engine.mute(True)
        self._show_pose()

    def _show_pose(self):
        self.poses_bar.setValue(self.pose)
        if self.pose < len(TRAINING_POSES):
            text, label = TRAINING_POSES[self.pose]
            self.title.setText(text)
            self.progress.setValue(0)
            self.btn.setEnabled(True)
        else:
            self._train()

    def _record(self):
        if self.pose >= len(TRAINING_POSES):
            self.engine.knn.save()
            config.KNN_ENABLED = True
            self.accept()
            return
        self.buf = []
        self.collecting = True
        self.btn.setEnabled(False)

    def feed(self, packet):
        pct = packet.get("flex_pct") or [0] * 4
        self.hand.set_state(pct)
        if not self.collecting:
            return
        self.buf.append(list(pct))
        need = int(self.RECORD_S * self.engine.rate_hz)
        self.progress.setValue(int(100 * len(self.buf) / need))
        if len(self.buf) >= need:
            self.collecting = False
            keep = self.buf[int(len(self.buf) * self.SETTLE_SHARE):]
            label = TRAINING_POSES[self.pose][1]
            self.X += keep
            self.Y += [label] * len(keep)
            self.P += [self.pose] * len(keep)
            self.pose += 1
            self._show_pose()

    def _train(self):
        knn = self.engine.knn
        knn.fit(self.X, self.Y, self.P)
        cv = knn.cross_validate()
        per = ", ".join(f"F{i + 1} {a * 100:.0f}%" for i, a in enumerate(cv["per_finger"]))
        self.title.setText("Training done")
        self.result.setText(
            f"{len(self.X)} points, k = {knn.k}.  Blocked 5-fold accuracy: "
            f"{cv['accuracy'] * 100:.1f}%  ({per}).\n"
            "Each time-block of every pose is predicted from the other blocks only, "
            "so neighbouring (near-identical) packets cannot inflate the score. "
            "Click Save to use it.")
        self.btn.setText("Save")
        self.btn.setEnabled(True)

    def _clear(self):
        if os.path.exists(config.KNN_TRAINING_FILE):
            os.remove(config.KNN_TRAINING_FILE)
        self.engine.knn.fit(np.zeros((0, 4)), np.zeros((0, 4)))
        QMessageBox.information(self, "KNN", "Training deleted. Notes use the threshold only.")

    def done(self, r):
        if r != QDialog.DialogCode.Accepted and self.pose >= len(TRAINING_POSES):
            # discard the unsaved model: back to the saved one, or to none
            if not self.engine.knn.load():
                self.engine.knn.fit(np.zeros((0, 4)), np.zeros((0, 4)))
        self.engine.mute(False)
        super().done(r)


# =============================================================================
class SettingsDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Settings")
        self.setMinimumSize(460, 600)
        os.makedirs(config.PROFILE_DIR, exist_ok=True)
        self.editors = {}
        form = QFormLayout()
        for key in config.SETTINGS_KEYS:
            v = getattr(config, key)
            if isinstance(v, bool):
                e = QCheckBox()
                e.setChecked(v)
            elif isinstance(v, int):
                e = QSpinBox()
                e.setRange(0, 1_000_000)
                e.setValue(v)
            elif isinstance(v, float):
                e = QDoubleSpinBox()
                e.setDecimals(3)
                e.setRange(-1e7, 1e7)
                e.setSingleStep(0.05 if abs(v) <= 1 else 1)
                e.setValue(v)
            elif key == "SERIAL_PROTOCOL":
                e = QComboBox()
                e.addItems(["csv", "binary"])
                e.setCurrentText(v)
            else:
                e = QLineEdit(str(v))
            self.editors[key] = e
            form.addRow(key, e)
        inner = QWidget()
        inner.setLayout(form)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(inner)

        self.profiles = QComboBox()
        self._list_profiles()
        load = QPushButton("Load profile")
        load.clicked.connect(self._load)
        save = QPushButton("Save as profile...")
        save.clicked.connect(self._save)
        apply_ = QPushButton("Apply")
        apply_.clicked.connect(self._apply)
        close = QPushButton("Close")
        close.clicked.connect(self.accept)

        top = QHBoxLayout()
        top.addWidget(QLabel("Profile:"))
        top.addWidget(self.profiles, 1)
        top.addWidget(load)
        bottom = QHBoxLayout()
        bottom.addWidget(save)
        bottom.addStretch(1)
        bottom.addWidget(apply_)
        bottom.addWidget(close)
        lay = QVBoxLayout(self)
        lay.addLayout(top)
        lay.addWidget(scroll, 1)
        note = QLabel("Apply changes the running app. Port, rate and protocol are used at the "
                      "next Connect; gesture thresholds at the next start. The saved profile "
                      "is loaded automatically at startup.")
        note.setWordWrap(True)
        lay.addWidget(note)
        lay.addLayout(bottom)

    def _list_profiles(self):
        self.profiles.clear()
        names = sorted(f[:-5] for f in os.listdir(config.PROFILE_DIR) if f.endswith(".json"))
        self.profiles.addItems(names)
        if config.ACTIVE_PROFILE in names:
            self.profiles.setCurrentText(config.ACTIVE_PROFILE)

    def _values(self) -> dict:
        out = {}
        for k, e in self.editors.items():
            if isinstance(e, QCheckBox):
                out[k] = e.isChecked()
            elif isinstance(e, (QSpinBox, QDoubleSpinBox)):
                out[k] = e.value()
            elif isinstance(e, QComboBox):
                out[k] = e.currentText()
            else:
                out[k] = e.text()
        return out

    def _apply(self):
        for k, v in self._values().items():
            setattr(config, k, v)

    def _save(self):
        name, ok = QInputDialog.getText(self, "Save profile", "Profile name:",
                                        text=self.profiles.currentText() or "default")
        if not ok or not name.strip():
            return
        name = "".join(c for c in name.strip() if c.isalnum() or c in "-_ ")
        with open(os.path.join(config.PROFILE_DIR, name + ".json"), "w", encoding="utf-8") as f:
            json.dump(self._values(), f, indent=2)
        with open(os.path.join(config.PROFILE_DIR, "_active.txt"), "w", encoding="utf-8") as f:
            f.write(name)
        config.ACTIVE_PROFILE = name
        self._apply()
        self._list_profiles()

    def _load(self):
        name = self.profiles.currentText()
        if not name:
            return
        with open(os.path.join(config.PROFILE_DIR, name + ".json"), encoding="utf-8") as f:
            values = json.load(f)
        for k, v in values.items():
            e = self.editors.get(k)
            if isinstance(e, QCheckBox):
                e.setChecked(bool(v))
            elif isinstance(e, (QSpinBox, QDoubleSpinBox)):
                e.setValue(v)
            elif isinstance(e, QComboBox):
                e.setCurrentText(str(v))
            elif e is not None:
                e.setText(str(v))
        with open(os.path.join(config.PROFILE_DIR, "_active.txt"), "w", encoding="utf-8") as f:
            f.write(name)
        config.ACTIVE_PROFILE = name
        self._apply()


# =============================================================================
class PerformanceWindow(QWidget):
    """Big, clean full-screen view: hand, gesture, notes. Esc / F11 closes."""

    def __init__(self, parent=None):
        super().__init__(parent, Qt.WindowType.Window)
        self.setWindowTitle("AirBeats — performance")
        self.setStyleSheet("background:#0d0f14;color:#f5f6fa;")
        self.hand = HandWidget()
        self.gesture = _big(size=40)
        self.gesture.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.notes = _big(size=72)
        self.notes.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.info = _big(size=16, bold=False)
        self.info.setAlignment(Qt.AlignmentFlag.AlignCenter)
        grid = QGridLayout(self)
        grid.addWidget(self.hand, 0, 0, 3, 1)
        grid.addWidget(self.gesture, 0, 1)
        grid.addWidget(self.notes, 1, 1)
        grid.addWidget(self.info, 2, 1)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)

    def update_state(self, packet, active):
        ms = packet.get("musical_state", {})
        held = ms.get("held_notes", [])
        self.hand.set_state(packet.get("flex_pct") or [0] * 4, active,
                            knn=ms.get("knn_probs"))
        self.gesture.setText(packet.get("gesture_name", "").replace("_", " "))
        self.notes.setText("  ".join(note_name(n) for n in held) or "—")
        self.info.setText(f"{ms.get('scale', '')}   bend {ms.get('pitch_bend', 0):+d}")

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key.Key_Escape, Qt.Key.Key_F11):
            self.close()
