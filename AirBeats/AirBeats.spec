# PyInstaller spec for the AirBeats desktop app.
# Build:  pyinstaller AirBeats.spec      (or run build_exe.bat)
# Result: dist/AirBeats.exe  (one file, no console window)
# The exe writes recordings/, calibration.json, knn_training.npz, profiles/,
# reports/ and AirBeats.log next to itself.

a = Analysis(
    ["app.py"],
    pathex=["."],
    hiddenimports=["matplotlib.backends.backend_agg"],
    excludes=["tkinter", "PyQt5", "PySide2", "PySide6", "sklearn", "IPython",
              "pytest", "matplotlib.backends.backend_tkagg",
              "visualization.dashboard"],
    noarchive=False,
)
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
