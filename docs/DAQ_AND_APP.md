# AirBeats: DAQ upgrades, desktop app and KNN note gate

## Run it

```
cd AirBeats
pip install pyqtgraph            # once (PyQt6, numpy, scipy, matplotlib already used)
python app.py                    # desktop app (PyQt6 + pyqtgraph)
python main.py                   # old terminal + matplotlib version, still works
python analysis/analyze.py recordings/<file>.csv [more.csv ...]   # HTML report
```

Upload `Arduino/AirBeats_DAQ/AirBeats_DAQ.ino` again first. The app also works with the old
firmware (it detects the 12-field lines), but then there are no sequence numbers, no CRC and no
rate control.

## Packaged app (AirBeats.exe)

Run `build_exe.bat` in the `AirBeats` folder. It produces `dist\AirBeats.exe`, a single file of
about 100 MB with no Python needed, and copies your `calibration.json` next to it. Copy that folder
anywhere and double-click the exe. It keeps `recordings\`, `calibration.json`, `knn_training.npz`,
`profiles\`, `reports\` and `AirBeats.log` next to itself. The first start takes a few seconds
while it unpacks.

## Disconnected-sensor guard

An analog pin with nothing connected "floats": it picks up hum, your hand and the previous
channel's voltage, so it looks like movement. Two checks catch it:

1. **Firmware probe:** once a second per channel (and for every pin at power-up), the board turns on
   the pin's internal pull-up for ~130 µs. A floating pin jumps to about 1023; a wired divider barely
   moves. The board sends `FLOAT <mask>` text lines, so the packet format is unchanged.
2. **Noise fallback** (works with the old firmware too): robust noise
   `1.4826·median(|x[n]−2x[n−1]+x[n−2]|)/√6` above 20 ADC counts. The median matters: on a real
   recording, a plain standard deviation flagged the pressure pad 27 % of the time during normal
   presses. The median never did.

A disconnected channel reads 0 %, so it cannot start notes or gestures, and a note it was holding is
released. You see it as a red "Sensors" light, "NOTHING CONNECTED" in the Acquisition table and
"no sensor" on the drawn hand. Turn it off with `FLOATING_GUARD` in Settings.

## A. DAQ upgrades

| # | Feature | Where |
|---|---|---|
| 1 | ADC → volts → sensor ohms (`V = ADC·5/1023`, `R = R_fixed·(5−V)/V`) | `processing/units.py`, Acquisition tab table, calibration wizard |
| 2 | Live packet loss %, corrupted %, jitter σ, real sampling rate | `acquisition/link_stats.py`, Acquisition tab, Health panel |
| 3 | Offline analysis: Welch PSD and Nyquist check, noise σ / SNR / ENOB, jitter histogram, before/after filters, Bode plot, HTML report | `analysis/analyze.py`, Analysis tab |
| 4 | Drift-free sampling with a **Timer1 compare-match ISR** (CTC, ÷64, `OCR1A = 250000/rate − 1`) | firmware |
| 5 | 16-bit sequence number + CRC-8 (poly 0x07) on every packet. Lost (sequence gaps) and corrupted (CRC failures) are counted separately | firmware + `serial_reader.py` |
| 6 | Binary frame, 30 bytes vs ≤ 83 bytes for CSV (2.8× smaller) | firmware + `serial_reader.py` |
| 7 | Two-way link: PC sends `RATE 25/50/100/200` and `MODE CSV/BIN` | toolbar Rate / Protocol |

### Packet formats

CSV v2 (14 fields): `seq,t_us,pressure,flex1,flex2,flex3,flex4,ax,ay,az,gx,gy,gz,crc`.
`crc` is the CRC-8 of every character before `,crc`, written in decimal.

Binary (30 bytes, little-endian):

| bytes | content |
|---|---|
| 0 | `0xAA` start byte |
| 1–2 | seq (uint16) |
| 3–6 | t_us (uint32, `micros()` at the timer tick) |
| 7–16 | pressure, flex1..4 (5 × uint16, raw ADC) |
| 17–22 | ax, ay, az (3 × int16, milli-g) |
| 23–28 | gx, gy, gz (3 × int16, 0.1 °/s) |
| 29 | CRC-8 of bytes 1–28 |

### Bandwidth at 115200 baud (capacity 11.5 kB/s)

| rate | CSV | binary |
|---|---|---|
| 25 Hz | 2.1 kB/s (18 %) | 0.8 kB/s (7 %) |
| 50 Hz | 4.2 kB/s (36 %) | 1.5 kB/s (13 %) |
| 100 Hz | 8.3 kB/s (72 %) | 3.0 kB/s (26 %) |
| 200 Hz | 16.6 kB/s (144 %): does not fit | 6.0 kB/s (52 %) |

**Use binary for 200 Hz.** At higher rates the firmware averages fewer ADC readings per channel
(16 at 25–50 Hz, 7 at 100 Hz, 3 at 200 Hz) so the five channels fit in half of each sample period.
Expect a little more noise at 200 Hz, which the report's ENOB column shows.

### Rate comparison for the report

For each rate in 25 / 50 / 100 / 200 Hz: pick the rate (binary for 200), click Record, move the
hand for ~30 s, then Stop. Then run:

```
python analysis/analyze.py recordings/a_25.csv recordings/b_50.csv recordings/c_100.csv recordings/d_200.csv
```

The first table compares the real rate, jitter and loss of every file.

### Definitions used in the report

- noise σ = std(x[n] − 2x[n−1] + x[n−2]) / √6. The second difference cancels smooth hand movement (white noise gives variance 6σ²), so this works on any recording, not only on a still hand.
- SNR = 20·log10(σ_signal / σ_noise).
- ENOB = log2(1024 / (σ_noise·√12)): the ideal ADC whose quantisation noise matches the measured noise.

## B. KNN note gate

**Problem:** the bend threshold alone cannot tell a real press from (a) a neighbour finger that is
dragged along (mechanical crosstalk) or (b) a relaxed hand whose fingers curl a little. Both play
wrong notes.

**Fix:** a k-nearest-neighbours classifier on the 4-finger bend vector
(`gesture_recognition/note_knn.py`, pure numpy).

1. *Tools → Train KNN note detector*: hold 10 labelled poses for 3 s each (relaxed hand, straight,
   each finger alone, three neighbouring pairs, fist). The first 25 % of each pose is dropped while
   you move into it.
2. Each packet becomes a point `x = [bend1..bend4]` with label `y = [play1..play4]`.
3. Live, the k = 7 nearest training points vote, weighted by 1/distance, giving P(play) per finger.
4. A note **starts** only if the bend threshold says ON **and** P(play) ≥ 0.6. Note-off still uses
   the threshold hysteresis.

The wizard reports a **blocked 5-fold accuracy**: each time-block of every pose is predicted from
the other blocks. Random splits would score near 100 %, because consecutive packets are almost
identical.

You can switch the gate on and off with the toolbar check box (`KNN_ENABLED`). The live P(play) bars
are on the Music tab. Training is saved in `knn_training.npz`.

## C. Desktop app (`python app.py`)

- **Toolbar:** COM port (found automatically, ⟳ to rescan), rate, protocol, Connect/Disconnect,
  Record/Stop (Ctrl+R), filter, scale, tilt-picks-scale, instrument, volume, KNN gate, test tone.
- **Acquisition tab:** raw channels; rate / loss / corrupted / jitter / throughput readouts; per-channel
  volts, ohms, noise σ, SNR, range used and a saturation warning (flex at 0/1023; pressure at 1023
  only, because 0 V is normal for an unpressed FSR).
- **Signal processing tab:** sliders for EMA α, moving-average window, Butterworth cutoff and median
  window. The signal before and after filtering is overlaid, with a live FFT and a 10 Hz marker.
- **Orientation tab:** roll and pitch gauges, a 3D block that follows the IMU, and re-zero.
- **Music tab:** drawn hand (fingers curl and change colour by bend %, glow when playing), gesture
  name with confidence bar and debounce ring, piano keyboard (pressed keys light up, playable notes
  marked), pitch bend, modulation, pressure, and KNN P(play).
- **Recordings tab:** list of sessions, replay (play/pause, seek, 0.5×/1×/2×), delete, notes per
  recording, export to CSV / HDF5 (`pip install h5py`) / MIDI / WAV. MIDI and WAV export run the
  recording through the same pipeline as the live app.
- **Analysis tab:** load CSVs, see channels, the timing histogram and the noise / ENOB / bandwidth
  table, and open the full HTML report.
- **Health panel:** green / yellow / red for serial link, sample rate, packet loss, audio,
  calibration, IMU, KNN gate and recording.
- **Tools:** calibration wizard (live ADC / V / Ω and progress bar for each step), KNN training,
  settings (edit `config.py` values, save/load named profiles in `profiles/`; the active profile is
  loaded at startup).
- **View:** light/dark theme, and performance mode (F11, full screen: hand, gesture, notes).
