@echo off
rem Builds dist\AirBeats.exe and copies the current calibration next to it.
rem Uses the "python" on PATH: every library the app needs must be installed
rem in THAT Python, or PyInstaller silently leaves it out of the exe.
cd /d "%~dp0"
echo Python used for the build:
python -c "import sys; print('  ' + sys.executable)"
python -m pip install --quiet -r requirements.txt pyinstaller || goto :fail
python -c "import PyQt6.QtWidgets, pyqtgraph, numpy, scipy.signal, matplotlib, serial, sounddevice, qrcode" || goto :missing
python -m PyInstaller --noconfirm --clean AirBeats.spec || goto :fail
if exist calibration.json copy /y calibration.json dist\ >nul
if exist knn_training.npz copy /y knn_training.npz dist\ >nul
echo.
echo Built dist\AirBeats.exe
exit /b 0
:missing
echo.
echo A required library is missing from this Python (see the error above).
echo Run:  python -m pip install -r requirements.txt
exit /b 1
:fail
echo.
echo Build failed (see above).
exit /b 1
