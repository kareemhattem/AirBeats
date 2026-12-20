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


def _log_to_file_when_packaged():
    """The packaged exe has no console: send prints and errors to a log file
    next to the exe (AirBeats.log) so problems can still be diagnosed."""
    if getattr(sys, "frozen", False):
        import config
        log = open(os.path.join(config.BASE_DIR, "AirBeats.log"), "w",
                   encoding="utf-8", buffering=1)
        sys.stdout = sys.stderr = log


def _keep_running_on_errors():
    """PyQt6 aborts the whole app on an exception inside a slot unless a
    custom excepthook is set. Log it instead and keep the instrument running."""
    import traceback

    def hook(exc_type, exc, tb):
        traceback.print_exception(exc_type, exc, tb)
    sys.excepthook = hook


def main():
    _log_to_file_when_packaged()
    _keep_running_on_errors()
    pg.setConfigOptions(antialias=True)
    app = QApplication(sys.argv)
    app.setApplicationName("AirBeats")
    win = MainWindow()
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
