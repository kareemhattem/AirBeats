@echo off
rem Builds dist\AirBeats.exe and copies the current calibration next to it.
cd /d "%~dp0"
python -m pip install --quiet pyinstaller pyqtgraph
python -m PyInstaller --noconfirm AirBeats.spec || exit /b 1
if exist calibration.json copy /y calibration.json dist\ >nul
if exist knn_training.npz copy /y knn_training.npz dist\ >nul
echo.
echo Built dist\AirBeats.exe
