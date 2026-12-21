# PyInstaller spec for the AirBeats desktop app.
# Build:  pyinstaller AirBeats.spec      (or run build_exe.bat)
# Result: dist/AirBeats.exe  (one file, no console window)
# The exe writes recordings/, calibration.json, knn_training.npz, profiles/,
# reports/ and AirBeats.log next to itself.

a = Analysis(
    ["app.py"],
    pathex=["."],
    hiddenimports=["matplotlib.backends.backend_agg",
                   "PyQt6.QtCore", "PyQt6.QtGui", "PyQt6.QtWidgets",
                   "qrcode"],
    excludes=["tkinter", "PyQt5", "PySide2", "PySide6", "sklearn", "IPython",
              "pytest", "matplotlib.backends.backend_tkagg",
              "visualization.dashboard"],
    noarchive=False,
)
# Refuse to build an exe that cannot start: PyInstaller only bundles what is
# installed in the Python running the build, and only warns when it is missing.
if not any(name.startswith("PyQt6") for name, *_ in a.pure):
    raise SystemExit("PyQt6 is not installed in this Python, so the exe would "
                     "crash on start. Run:  python -m pip install -r requirements.txt")

pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="AirBeats",
    console=False,
    upx=False,
)
