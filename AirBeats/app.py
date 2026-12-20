# =============================================================================
# AirBeats — desktop app entry point (PyQt6 + pyqtgraph)
#   python app.py
# The terminal + matplotlib version is still available:  python main.py
# =============================================================================

import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import pyqtgraph as pg
from PyQt6.QtWidgets import QApplication

from gui.main_window import MainWindow


def main():
    pg.setConfigOptions(antialias=True)
    app = QApplication(sys.argv)
    app.setApplicationName("AirBeats")
    win = MainWindow()
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
