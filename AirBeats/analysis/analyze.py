# =============================================================================
# AirBeats — Offline DAQ analysis
# analysis/analyze.py
#
#   python analysis/analyze.py recordings/a.csv [more.csv ...] [-o out_dir]
#
# Reads one or more recorded CSVs and writes a self-contained HTML report
# (figures embedded) with:
#   1. Timing: real sampling rate, jitter, lost packets, timing histogram
#   2. Spectrum (Welch PSD) of every channel, with the 10 Hz and Nyquist
#      (fs/2) lines and the 99 % power bandwidth -> proves fs is high enough
#   3. Noise sigma, SNR and ENOB per channel
#   4. Before/after plots of every filter on the busiest flex channel
#   5. Frequency response (Bode plot) of the linear filters
#   6. Rate comparison (several files, e.g. 25/50/100/200 Hz) and the
#      text-vs-binary bandwidth table
#
# Definitions (also printed in the report):
#   noise sigma  = std(x[n] - 2x[n-1] + x[n-2]) / sqrt(6). The second
#                  difference cancels the (locally linear) hand movement and
#                  keeps the sample-to-sample noise; for white noise its
#                  variance is 6 sigma^2. Works on any recording, not only on a
#                  still hand.
#   SNR (dB)     = 20 log10(sigma_signal / sigma_noise)
#   ENOB (bits)  = log2(1024 / (sigma_noise_LSB * sqrt(12)))  (ADC channels),
#                  i.e. the ideal ADC whose quantisation noise (1 LSB/sqrt(12))
#                  equals the measured noise. Capped at the 10-bit resolution.
# =============================================================================

import argparse
import base64
import csv
import io
import math
import os
import sys
import webbrowser
from datetime import datetime

_HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from scipy import signal

import config
from processing.filters import (EMAFilter, MovingAverageFilter, ButterworthFilter,
                                MedianFilter, filter_coefficients)

CHANNELS = ["Pressure", "Flex1", "Flex2", "Flex3", "Flex4",
            "AccelX", "AccelY", "AccelZ", "GyroX", "GyroY", "GyroZ"]
UNITS = ["ADC"] * 5 + ["g"] * 3 + ["deg/s"] * 3
ADC_CHANNELS = 5
SIGNAL_BAND_HZ = 10.0

BAUD = config.SERIAL_BAUD
CSV_BYTES = 83       # longest CSV v2 line (seq 65535, t_us 2^32-1, 4-dec floats)
BIN_BYTES = 30


# =============================================================================
# Loading
# =============================================================================

def load(path: str) -> dict:
    cols = {c: [] for c in CHANNELS}
    t_us, seq = [], []
    with open(path, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            try:
                t = (float(row["timestamp_us"]) if row.get("timestamp_us")
                     else float(row["timestamp_ms"]) * 1000.0)
                vals = [float(row[c]) for c in CHANNELS]
            except (KeyError, ValueError):
                continue
            t_us.append(t)
            seq.append(int(row["seq"]) if row.get("seq") else -1)
            for c, v in zip(CHANNELS, vals):
                cols[c].append(v)
    t = np.array(t_us)
    t = np.unwrap(t, period=2.0 ** 32) if len(t) else t    # micros() wrap
    return {
        "name": os.path.basename(path),
        "t_s": (t - t[0]) / 1e6 if len(t) else t,
        "seq": np.array(seq),
        "x": {c: np.array(v) for c, v in cols.items()},
    }


# =============================================================================
# Metrics
# =============================================================================

def timing(rec: dict) -> dict:
    t = rec["t_s"]
    dt = np.diff(t) * 1000.0                       # ms
    seq = rec["seq"]
    if len(dt) == 0:
        return {"n": len(t), "fs": 0, "dt": dt}
    has_seq = len(seq) and (seq >= 0).all()
    if has_seq:
        gaps = np.diff(seq) % 65536
        lost = int(np.clip(gaps - 1, 0, None).sum())
        dt_ok = dt[gaps == 1]                      # consecutive samples only
    else:
        nominal = np.median(dt)
        steps = np.round(dt / nominal).astype(int)
        lost = int(np.clip(steps - 1, 0, None).sum())
        dt_ok = dt[steps == 1]
    mean = float(dt_ok.mean()) if len(dt_ok) else float(dt.mean())
    return {
        "n": len(t),
        "duration_s": float(t[-1]),
        "fs": 1000.0 / mean,
        "interval_ms": mean,
        "jitter_ms": float(dt_ok.std()) if len(dt_ok) else 0.0,
        "jitter_peak_ms": float(np.abs(dt_ok - mean).max()) if len(dt_ok) else 0.0,
        "lost": lost,
        "loss_pct": 100.0 * lost / (len(t) + lost),
        "seq_source": "sequence numbers" if has_seq else "timestamp gaps (old firmware)",
        "dt": dt_ok,
    }


def noise_stats(x: np.ndarray, is_adc: bool) -> dict:
    sig_noise = float(np.std(np.diff(x, 2)) / math.sqrt(6)) if len(x) > 3 else 0.0
    sig_signal = float(np.std(x))
    snr = 20 * math.log10(sig_signal / sig_noise) if sig_noise > 0 and sig_signal > 0 else float("inf")
    enob = None
    if is_adc:
        if sig_noise > 0:
            enob = min(config.ADC_RESOLUTION_BITS,
                       math.log2(1024 / (sig_noise * math.sqrt(12))))
        else:
            enob = float(config.ADC_RESOLUTION_BITS)
    return {"noise": sig_noise, "signal": sig_signal, "snr_db": snr, "enob": enob}


def spectrum(x: np.ndarray, fs: float):
    x = signal.detrend(x)
    nper = int(min(len(x), max(64, 4 * fs)))
    f, pxx = signal.welch(x, fs=fs, nperseg=nper)
    ac = pxx[1:]                                   # ignore DC
    total = ac.sum()
    if total <= 0:
        return f, pxx, 0.0, 100.0
    cum = np.cumsum(ac) / total
    f99 = float(f[1:][np.searchsorted(cum, 0.99)])
    below = float(100.0 * ac[f[1:] <= SIGNAL_BAND_HZ].sum() / total)
    return f, pxx, f99, below


# =============================================================================
# Figures
# =============================================================================

def _png(fig) -> str:
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=110, bbox_inches="tight")
    plt.close(fig)
    return base64.b64encode(buf.getvalue()).decode()


def fig_timing(recs, tims) -> str:
    fig, ax = plt.subplots(figsize=(9, 3.5))
    for r, tm in zip(recs, tims):
        if len(tm["dt"]):
            m = tm["dt"].mean()
            rng = (min(tm["dt"].min(), m - 0.5), max(tm["dt"].max(), m + 0.5))
            ax.hist(tm["dt"], bins=60, range=rng, alpha=0.6,
                    label=f"{r['name']} ({tm['fs']:.1f} Hz, σ={tm['jitter_ms']:.3f} ms)")
    ax.set_xlabel("interval between consecutive samples (ms)")
    ax.set_ylabel("count")
    ax.set_title("Timing histogram (jitter)")
    ax.legend(fontsize=8)
    return _png(fig)


def fig_spectra(rec, fs) -> tuple:
    fig, axes = plt.subplots(4, 3, figsize=(12, 11))
    rows = []
    for ax, c, u in zip(axes.flat, CHANNELS, UNITS):
        f, pxx, f99, below = spectrum(rec["x"][c], fs)
        rows.append((c, f99, below))
        ax.semilogy(f, pxx + 1e-12, lw=1)
        ax.axvline(SIGNAL_BAND_HZ, color="tab:orange", ls="--", lw=1)
        ax.axvline(fs / 2, color="tab:red", ls=":", lw=1)
        ax.set_title(f"{c}  (99% power < {f99:.1f} Hz)", fontsize=9)
        ax.set_xlabel("Hz", fontsize=8)
        ax.set_ylabel(f"{u}²/Hz", fontsize=8)
        ax.tick_params(labelsize=7)
    axes.flat[-1].axis("off")
    axes.flat[-1].text(0.05, 0.5, "orange - - : 10 Hz (gesture band)\n"
                       f"red ··· : Nyquist fs/2 = {fs / 2:.1f} Hz",
                       fontsize=10, va="center")
    fig.suptitle(f"Power spectral density (Welch) — {rec['name']}")
    fig.tight_layout()
    return _png(fig), rows


def _busiest_flex(rec) -> str:
    return max(CHANNELS[1:5], key=lambda c: np.std(rec["x"][c]))


def fig_filters(rec, fs) -> str:
    c = _busiest_flex(rec)
    x = rec["x"][c]
    t = rec["t_s"]
    # 5-second window with the most movement
    w = int(min(len(x), 5 * fs))
    if len(x) > w:
        energy = np.convolve(np.abs(np.diff(x, prepend=x[0])), np.ones(w), "valid")
        s = int(np.argmax(energy))
    else:
        s = 0
    sl = slice(s, s + w)
    filters = [
        ("EMA α=%.2f" % config.EMA_ALPHA, EMAFilter(config.EMA_ALPHA)),
        ("Moving average N=%d" % config.MA_WINDOW, MovingAverageFilter(config.MA_WINDOW)),
        ("Butterworth %.0f Hz" % config.BUTTERWORTH_CUTOFF_HZ,
         ButterworthFilter(config.BUTTERWORTH_CUTOFF_HZ, fs, config.BUTTERWORTH_ORDER)),
        ("Median N=%d" % config.MEDIAN_WINDOW, MedianFilter(config.MEDIAN_WINDOW)),
    ]
    fig, axes = plt.subplots(len(filters), 1, figsize=(10, 9), sharex=True)
    for ax, (label, flt) in zip(axes, filters):
        y = np.array([flt.update(v) for v in x])
        ax.plot(t[sl], x[sl], color="0.6", lw=1, label="raw")
        ax.plot(t[sl], y[sl], color="tab:blue", lw=1.5, label=label)
        ax.set_ylabel("ADC")
        ax.legend(loc="upper right", fontsize=8)
    axes[-1].set_xlabel("time (s)")
    fig.suptitle(f"Before / after filtering — {c} ({rec['name']})")
    fig.tight_layout()
    return _png(fig)


def fig_bode(fs) -> str:
    specs = [
        ("EMA α=%.2f" % config.EMA_ALPHA, "ema", {"alpha": config.EMA_ALPHA}),
        ("Moving average N=%d" % config.MA_WINDOW, "moving_average", {"window": config.MA_WINDOW}),
        ("Butterworth %.0f Hz, order %d" % (config.BUTTERWORTH_CUTOFF_HZ, config.BUTTERWORTH_ORDER),
         "butterworth", {"cutoff_hz": config.BUTTERWORTH_CUTOFF_HZ, "order": config.BUTTERWORTH_ORDER}),
    ]
    fig, (am, ap) = plt.subplots(2, 1, figsize=(9, 6), sharex=True)
    for label, name, p in specs:
        b, a = filter_coefficients(name, fs, **p)
        f, h = signal.freqz(b, a, worN=1024, fs=fs)
        am.plot(f, 20 * np.log10(np.abs(h) + 1e-12), label=label)
        ap.plot(f, np.degrees(np.unwrap(np.angle(h))), label=label)
    for ax in (am, ap):
        ax.axvline(SIGNAL_BAND_HZ, color="tab:orange", ls="--", lw=1)
        ax.grid(alpha=0.3)
    am.axhline(-3, color="0.5", ls=":", lw=1)
    am.set_ylim(-40, 3)
    am.set_ylabel("magnitude (dB)")
    ap.set_ylabel("phase (deg)")
    ap.set_xlabel("frequency (Hz)")
    am.legend(fontsize=8)
    am.set_title(f"Filter frequency response at fs = {fs:.0f} Hz "
                 "(median filter is non-linear: no Bode plot)")
    return _png(fig)


# =============================================================================
# Report
# =============================================================================

def _table(header, rows) -> str:
    h = "".join(f"<th>{c}</th>" for c in header)
    b = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows)
    return f"<table><tr>{h}</tr>{b}</table>"


def bandwidth_rows():
    cap = BAUD / 10.0               # 8N1: 10 bits on the wire per byte
    rows = []
    for hz in config.SAMPLE_RATE_CHOICES:
        csv_u = 100 * hz * CSV_BYTES / cap
        bin_u = 100 * hz * BIN_BYTES / cap
        rows.append((f"{hz} Hz",
                     f"{hz * CSV_BYTES / 1000:.1f} kB/s ({csv_u:.0f} %)" + (" ✗" if csv_u > 100 else ""),
                     f"{hz * BIN_BYTES / 1000:.1f} kB/s ({bin_u:.0f} %)" + (" ✗" if bin_u > 100 else "")))
    return rows


def build_report(paths: list, out_dir: str) -> str:
    recs = [load(p) for p in paths]
    recs = [r for r in recs if len(r["t_s"]) > 10]
    if not recs:
        raise ValueError("No usable samples in the given file(s).")
    tims = [timing(r) for r in recs]
    main, mt = recs[0], tims[0]
    fs = mt["fs"]

    parts = [f"<h1>AirBeats DAQ analysis</h1><p>Generated {datetime.now():%Y-%m-%d %H:%M}. "
             f"Main recording: <b>{main['name']}</b></p>"]

    # 1. timing
    parts.append("<h2>1. Sampling rate, packet loss and jitter</h2>")
    parts.append(_table(
        ["file", "samples", "duration", "real rate", "mean interval", "jitter σ",
         "peak jitter", "lost", "loss", "loss counted from"],
        [(r["name"], t["n"], f"{t['duration_s']:.1f} s", f"{t['fs']:.2f} Hz",
          f"{t['interval_ms']:.3f} ms", f"{t['jitter_ms']:.3f} ms",
          f"{t['jitter_peak_ms']:.3f} ms", t["lost"], f"{t['loss_pct']:.2f} %",
          t["seq_source"]) for r, t in zip(recs, tims)]))
    parts.append(f'<img src="data:image/png;base64,{fig_timing(recs, tims)}">')
    if len(recs) > 1:
        parts.append("<p>Several files: compare the rate, jitter and loss rows above "
                     "(e.g. 25 / 50 / 100 / 200 Hz recordings).</p>")

    # bandwidth
    parts.append("<h3>Text vs binary bandwidth at %d baud</h3>" % BAUD)
    parts.append(f"<p>CSV line ≤ {CSV_BYTES} bytes, binary frame {BIN_BYTES} bytes "
                 f"({CSV_BYTES / BIN_BYTES:.1f}× smaller). Link capacity = baud / 10 = "
                 f"{BAUD / 10 / 1000:.1f} kB/s. ✗ = does not fit.</p>")
    parts.append(_table(["rate", "CSV text", "binary"], bandwidth_rows()))

    # 2. spectrum
    img, frows = fig_spectra(main, fs)
    near = [c for c, f99, _ in frows if f99 > 0.8 * fs / 2]
    parts.append("<h2>2. Frequency content and Nyquist</h2>")
    verdict = (f"All channels have 99 % of their power below {0.8 * fs / 2:.1f} Hz, "
               "so nothing is lost to aliasing." if not near else
               f"Channels {', '.join(near)} still have power close to Nyquist. Compare "
               f"their 'power below {SIGNAL_BAND_HZ:.0f} Hz' column: the hand motion is in "
               "that band; the rest is broadband noise (spikes from loose contacts, IMU "
               "vibration), which the digital low-pass filters remove.")
    parts.append(f"<p>Hand-gesture content lies below {SIGNAL_BAND_HZ:.0f} Hz, so Nyquist "
                 f"requires fs ≥ 2 × {SIGNAL_BAND_HZ:.0f} = {2 * SIGNAL_BAND_HZ:.0f} Hz. "
                 f"This recording was sampled at {fs:.1f} Hz (Nyquist frequency {fs / 2:.1f} Hz), "
                 f"a margin of {fs / (2 * SIGNAL_BAND_HZ):.1f}×. {verdict}</p>")
    parts.append(_table(["channel", "99 % power below", f"power below {SIGNAL_BAND_HZ:.0f} Hz"],
                        [(c, f"{f99:.2f} Hz", f"{b:.1f} %") for c, f99, b in frows]))
    parts.append(f'<img src="data:image/png;base64,{img}">')

    # 3. noise
    parts.append("<h2>3. Noise, SNR and ENOB</h2>")
    parts.append("<p>noise σ = std(x[n]−2x[n−1]+x[n−2])/√6 &nbsp;·&nbsp; SNR = 20·log10(σ<sub>signal</sub>/σ<sub>noise</sub>)"
                 " &nbsp;·&nbsp; ENOB = log2(1024 / (σ<sub>noise,LSB</sub>·√12)), capped at 10 bits.</p>")
    rows = []
    for i, (c, u) in enumerate(zip(CHANNELS, UNITS)):
        s = noise_stats(main["x"][c], i < ADC_CHANNELS)
        rows.append((c, f"{s['noise']:.4f} {u}", f"{s['signal']:.3f} {u}",
                     "∞" if math.isinf(s["snr_db"]) else f"{s['snr_db']:.1f} dB",
                     "—" if s["enob"] is None else f"{s['enob']:.2f} bits"))
    parts.append(_table(["channel", "noise σ", "signal σ", "SNR", "ENOB"], rows))

    # 4 + 5. filters
    parts.append("<h2>4. Before / after filtering</h2>")
    parts.append(f'<img src="data:image/png;base64,{fig_filters(main, fs)}">')
    parts.append("<h2>5. Filter frequency response (Bode)</h2>")
    parts.append(f'<img src="data:image/png;base64,{fig_bode(fs)}">')

    css = ("body{font-family:Segoe UI,Arial,sans-serif;max-width:1100px;margin:24px auto;"
           "color:#222}table{border-collapse:collapse;margin:8px 0 16px}td,th{border:1px solid #ccc;"
           "padding:4px 8px;font-size:13px}th{background:#f0f0f0}img{max-width:100%}"
           "h2{border-bottom:2px solid #ddd;padding-bottom:4px;margin-top:32px}")
    html = f"<!DOCTYPE html><html><head><meta charset='utf-8'><title>AirBeats DAQ analysis</title>" \
           f"<style>{css}</style></head><body>{''.join(parts)}</body></html>"

    os.makedirs(out_dir, exist_ok=True)
    out = os.path.join(out_dir, os.path.splitext(main["name"])[0] + "_report.html")
    with open(out, "w", encoding="utf-8") as f:
        f.write(html)
    return out


def main():
    ap = argparse.ArgumentParser(description="AirBeats offline DAQ analysis")
    ap.add_argument("csv", nargs="+", help="recorded CSV file(s)")
    ap.add_argument("-o", "--out", default=os.path.join(_HERE, "reports"))
    ap.add_argument("--no-open", action="store_true")
    a = ap.parse_args()
    out = build_report(a.csv, a.out)
    print(f"Report written: {out}")
    if not a.no_open:
        webbrowser.open("file:///" + os.path.abspath(out).replace("\\", "/"))


if __name__ == "__main__":
    main()
